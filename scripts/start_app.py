"""Check that everything the full application needs is ready, fix what can be fixed here, then start it.

Run from the repository root:

    python -m scripts.start_app                 # check everything, then open the app in the browser
    python -m scripts.start_app --full-checks   # also read change notices for every BOM line
    python -m scripts.start_app --check         # only check, start nothing

In order, it checks:
  1. Python 3.11 or newer.
  2. The packages in requirements.txt, and installs them with pip if any are missing.
  3. The settings file ~/.bom-obsolescence.env, and creates it from the example if it is missing.
  4. The DigiKey credentials, by signing in and looking up one part (STM32F103C8T6).
  5. The DigiKey user login that change notices (PCNs) need, and offers to do it here.
  6. Nimble for the Evidence Researcher and Qwen for the Alternative Finder, through SSH. This script never opens SSH itself;
     it tells you the commands and can wait while you run them.
  7. Nexar (optional).
Then it starts the UI server (python -m bom_scaffold.ui_server) with the Evidence Researcher on,
so Nimble classifies the change notices that are fetched.
"""
from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {"openpyxl": "openpyxl", "python_calamine": "python-calamine", "pypdf": "pypdf"}
CALLBACK = "https://localhost"   # must match the OAuth Callback on the DigiKey app
# One manufacturer only: DigiKey answers 404 "duplicate products" for part numbers
# several makers share (NE555P, TL072CDR since 2026-10), which fails this check.
TEST_PART = "STM32F103C8T6"

failures: list[str] = []


def say(mark: str, title: str, detail: str = "", fix: str = "") -> None:
    """One result line: [ok] passed, [!!] works with limits, [XX] must be fixed, [--] information."""
    print(f"[{mark}] {title}" + (f": {detail}" if detail else ""))
    for line in fix.strip("\n").splitlines():
        print(f"       {line}")
    if mark == "XX":
        failures.append(title)


def ask(question: str, default: bool) -> bool:
    """Yes/no question; without a terminal (or on end of input) the default is taken."""
    if not sys.stdin.isatty():
        return default
    try:
        answer = input(f"       {question} [{'Y/n' if default else 'y/N'}] ").strip().lower()
    except EOFError:
        return default
    return default if not answer else answer.startswith("y")


def heading(text: str) -> None:
    print(f"\n{text}")


# ---------- 1. Python ----------
def check_python() -> None:
    heading("Python")
    version = ".".join(map(str, sys.version_info[:3]))
    if sys.version_info < (3, 11):
        say("XX", "Python 3.11 or newer", f"this is {version}",
            "Install Python 3.11+ from python.org, then run this script with it (py -3.11 -m scripts.start_app).")
        finish()
    say("ok", "Python", f"{version} at {sys.executable}")


# ---------- 2. Packages ----------
def missing_packages() -> list[str]:
    importlib.invalidate_caches()
    return [name for module, name in PACKAGES.items() if importlib.util.find_spec(module) is None]


def check_packages(install: bool) -> None:
    heading("Packages")
    missing = missing_packages()
    if missing and install:
        print(f"       Installing {', '.join(missing)} from requirements.txt ...")
        result = subprocess.run([sys.executable, "-m", "pip", "install", "-r", str(ROOT / "requirements.txt")])
        if result.returncode != 0:
            say("XX", "pip install", f"exit code {result.returncode}",
                f"Run it yourself to see why: {sys.executable} -m pip install -r requirements.txt")
            return
        missing = missing_packages()
    if missing:
        say("XX", "Packages", f"missing {', '.join(missing)}", "Run: pip install -r requirements.txt")
    else:
        say("ok", "Packages", "openpyxl, python-calamine and pypdf (reads change-notice PDFs) are installed")


# ---------- 3. Settings file ----------
def check_settings() -> Path:
    heading("Settings")
    from bom_scaffold.settings import DEFAULT_ENV_FILE, SettingsError, load_environment

    if not DEFAULT_ENV_FILE.exists():
        shutil.copyfile(ROOT / ".bom-obsolescence.env.example", DEFAULT_ENV_FILE)
        say("!!", "Settings file", f"created {DEFAULT_ENV_FILE} from the example",
            "Fill in DIGIKEY_CLIENT_ID, DIGIKEY_CLIENT_SECRET and DIGIKEY_ACCOUNT_ID there, "
            "and set DIGIKEY_SANDBOX=false.")
    else:
        say("ok", "Settings file", str(DEFAULT_ENV_FILE))
    try:
        load_environment()
    except SettingsError as error:
        say("XX", "Settings file", str(error))
    return DEFAULT_ENV_FILE


# ---------- 4. DigiKey ----------
def check_digikey(env_file: Path):
    heading("DigiKey")
    from bom_scaffold.clients.digikey import DigiKeyClient, DigiKeyError

    try:
        client = DigiKeyClient.from_environment()
    except DigiKeyError as error:
        say("XX", "DigiKey settings", str(error),
            f"Fill in DIGIKEY_CLIENT_ID, DIGIKEY_CLIENT_SECRET and DIGIKEY_ACCOUNT_ID in {env_file}.\n"
            "They come from your app at developer.digikey.com (Product Information API).")
        return None
    host = client.base_url.removeprefix("https://")
    if "sandbox" in host:
        say("!!", "DigiKey sandbox", "DIGIKEY_SANDBOX=true, so DigiKey returns test data, not real parts",
            f"For real results set DIGIKEY_SANDBOX=false in {env_file} (with production app credentials).")
    try:
        client._two_legged_token()
        say("ok", "DigiKey sign-in", f"the app credentials work at {host}")
    except DigiKeyError as error:
        say("XX", "DigiKey sign-in", str(error),
            "Check the client ID and secret, and that DIGIKEY_SANDBOX matches the app (sandbox or production).")
        return None
    try:
        product = client.product_details(TEST_PART).get("Product") or {}
        status = (product.get("ProductStatus") or {}).get("Status", "no status given")
        say("ok", "DigiKey lookup", f"{TEST_PART} is '{status}'")
    except DigiKeyError as error:
        say("XX", "DigiKey lookup", f"{TEST_PART}: {error}", "Check DIGIKEY_ACCOUNT_ID and DIGIKEY_SITE.")
    return client


# ---------- 5. DigiKey user login (change notices) ----------
def sign_in(client) -> bool:
    """The one-time DigiKey user login, done in the browser; saves the tokens like digikey_login does."""
    from bom_scaffold.clients.digikey_tokens import TokenStoreError
    from scripts.lifecycle.digikey_login import authorize_url, code_from, exchange

    url = authorize_url(client.client_id, CALLBACK)
    print("       1. Sign in to DigiKey in the browser window that opens (or open this link):")
    print(f"          {url}")
    print(f"       2. The browser then ends on a {CALLBACK}/?code=... page that does not load. That is expected.")
    print("       3. Copy that whole address and paste it here.")
    webbrowser.open(url)
    try:
        address = input("       Address: ").strip()
    except EOFError:
        return False
    if not address:
        return False
    try:
        client.token_store.save(exchange(client.client_id, client.client_secret, CALLBACK, code_from(address)))
    except SystemExit as stop:   # exchange() reports a refused or unreachable code this way
        say("!!", "DigiKey user login", str(stop))
        return False
    except TokenStoreError as error:
        say("!!", "DigiKey user login", str(error))
        return False
    return True


def check_pcn_login(client, full_checks: bool) -> bool:
    heading("Change notices (PCNs)")
    from bom_scaffold.clients.digikey import DigiKeyError

    if client is None:
        say("--", "DigiKey user login", "skipped until the DigiKey sign-in works")
        return False
    if client._three_legged_access_token:
        say("ok", "DigiKey user login", "DIGIKEY_THREE_LEGGED_ACCESS_TOKEN is set (it does not refresh itself)")
        return True
    store = client.token_store
    problem = ""
    if not store.exists():
        problem = f"no login saved at {store.path}"
    else:
        try:
            client._user_token()   # refreshes and saves the login when it is due
            say("ok", "DigiKey user login", f"valid, saved at {store.path}")
            return True
        except DigiKeyError as error:
            problem = str(error)
    say("!!", "DigiKey user login", problem)
    if sys.stdin.isatty():
        print(f"       The app registered at developer.digikey.com must have {CALLBACK} as its OAuth Callback.")
    if sys.stdin.isatty() and ask("Sign in to DigiKey now?", True) and sign_in(client):
        say("ok", "DigiKey user login", f"saved at {store.path}")
        return True
    say("!!", "Change notices", "will not be read until the DigiKey user login is done",
        "Later: python -m scripts.lifecycle.digikey_login url, then ... exchange \"<address>\"")
    if full_checks:
        print("       --full-checks has no effect without it.")
    return False


# ---------- 6. The model ----------
def model_status(model) -> tuple[bool, str]:
    """(serving the configured model, what was found)."""
    headers = {"Accept": "application/json"}
    if model.api_key:
        headers["Authorization"] = f"Bearer {model.api_key}"
    try:
        with urlopen(Request(f"{model.base_url}/models", headers=headers), timeout=5) as response:
            ids = [item.get("id") for item in json.loads(response.read()).get("data", [])]
    except (URLError, OSError, ValueError):
        return False, f"nothing answers at {model.base_url}"
    if model.model in ids:
        return True, f"{model.model} at {model.base_url}"
    return False, f"{model.base_url} serves {', '.join(map(str, ids)) or 'no model'}, not {model.model}"


def nimble_status(model) -> tuple[bool, str]:
    """Check the installed Ollama model name without loading its weights."""
    try:
        with urlopen(Request(f"{model.base_url}/api/tags"), timeout=5) as response:
            names = [item["name"] for item in json.loads(response.read())["models"]]
    except (URLError, OSError, ValueError, KeyError, TypeError):
        return False, f"nothing answers with an Ollama model list at {model.base_url}"
    # Ollama's list includes the tag even when the configured name omits it.
    expected = model.model if ":" in model.model.rsplit("/", 1)[-1] else f"{model.model}:latest"
    if expected in names:
        return True, f"{model.model} at {model.base_url}"
    return False, f"{model.base_url} lists {', '.join(map(str, names)) or 'no model'}, not {model.model}"


def check_nimble_model() -> None:
    heading("Evidence Researcher (Nimble)")
    from bom_scaffold.clients.model_client import DecisionModelClient, ModelClientError

    try:
        model = DecisionModelClient.from_environment()
    except ModelClientError as error:
        say("XX", "Nimble settings", str(error), "Check NIMBLE_BASE_URL, NIMBLE_MODEL and NIMBLE_TIMEOUT_SECONDS.")
        return
    ready, found = nimble_status(model)
    if ready:
        say("ok", "Nimble model", found)
        return
    target = os.getenv("LIGHTNING_SSH_TARGET", "").strip() or "s_xxxxxxxx@ssh.lightning.ai"
    say("!!", "Nimble model", found, f"""
Start Ollama in the Studio with Nimble installed, then open the forward on this computer:
  .\\scripts\\model_tunnel.ps1 -Target {target}
See docs/model-tunnel.md for the pinned version and warm-up request.
Without Nimble, fetched notices cannot be classified; the app reports the research failure.""")
    if not ask("Wait here while you start Nimble?", False):
        return
    print("       Waiting for Nimble (Ctrl+C to go on without it) ", end="", flush=True)
    try:
        while not ready:
            time.sleep(5)
            print(".", end="", flush=True)
            ready, found = nimble_status(model)
        print()
        say("ok", "Nimble model", found)
    except KeyboardInterrupt:
        print()
        say("!!", "Nimble model", "going on without it")


def check_alternative_model() -> None:
    heading("Alternative Finder (Qwen)")
    from bom_scaffold.clients.model_client import ModelClientError, OpenAICompatibleClient

    try:
        model = OpenAICompatibleClient.from_environment()
    except ModelClientError as error:
        say("XX", "Model settings", str(error), "Check VLLM_BASE_URL, VLLM_MODEL and VLLM_TIMEOUT_SECONDS.")
        return
    ready, found = model_status(model)
    if ready:
        say("ok", "Model", found)
        return
    target = os.getenv("LIGHTNING_SSH_TARGET", "").strip() or "s_xxxxxxxx@ssh.lightning.ai"
    say("!!", "Model", found, f"""
1. Start the Lightning Studio and run in its terminal:
     vllm serve {model.model} --host 127.0.0.1 --port 8000 --max-model-len 8192 --max-num-seqs 1 --dtype half \\
       --gpu-memory-utilization 0.45 --enable-auto-tool-choice --tool-call-parser hermes
   and wait for "Application startup complete".
   The last two flags are required by the Qwen benchmark researcher: it asks for one named tool and
   reads the structured tool call back, and without a tool parser the call arrives as plain text.
   Forgetting them fails every Qwen-researched line with evidence_researcher_tool_call_invalid.
2. On this computer, in another terminal that stays open:
     .\\scripts\\model_tunnel.ps1 -Target {target}
   (or: ssh -N -L 127.0.0.1:8000:127.0.0.1:8000 {target})
Without Qwen, replacement explanations use Python's wording. Results are marked partial.
The Nimble Evidence Researcher uses its own endpoint.""")
    if not ask("Wait here while you start it?", False):
        return
    print("       Waiting for the model (Ctrl+C to go on without it) ", end="", flush=True)
    try:
        while not ready:
            time.sleep(5)
            print(".", end="", flush=True)
            ready, found = model_status(model)
        print()
        say("ok", "Model", found)
    except KeyboardInterrupt:
        print()
        say("!!", "Model", "going on without it")


def check_model() -> None:
    check_nimble_model()
    check_alternative_model()


# ---------- 7. Nexar ----------
def check_nexar() -> None:
    heading("Nexar (optional)")
    if not os.getenv("NEXAR_CLIENT_ID", "").strip():
        say("--", "Nexar", "not set up; replacements use DigiKey only")
    elif os.getenv("NEXAR_LIVE_CALLS", "").strip().lower() in {"1", "true", "yes"}:
        say("!!", "Nexar", "live calls are on, and every run spends part of the lifetime allowance",
            "Set NEXAR_LIVE_CALLS=false in the settings file unless this run is meant to spend it.")
    else:
        say("--", "Nexar", "set up, live calls off (NEXAR_LIVE_CALLS=false)")


def finish(code: int | None = None) -> None:
    print()
    if failures:
        print(f"Not ready. Fix: {', '.join(failures)}. Then run this again.")
        sys.exit(1 if code is None else code)
    if code is not None:
        sys.exit(code)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--check", action="store_true", help="only check; do not start the app")
    parser.add_argument("--full-checks", action="store_true",
                        help="read change notices for every BOM line (one DigiKey call per line; 50 per window)")
    parser.add_argument("--port", type=int, default=8765, help="port for the app (default 8765)")
    parser.add_argument("--no-open", action="store_true", help="do not open the browser")
    parser.add_argument("--no-install", action="store_true", help="do not install missing packages")
    args = parser.parse_args()
    os.chdir(ROOT)   # the runs folder and the Alternative Finder cache live in the repository
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))

    print("Checking the BOM obsolescence app. [ok] ready  [!!] works with limits  [XX] must be fixed  [--] information")
    check_python()
    check_packages(install=not args.no_install)
    if failures:
        finish()
    env_file = check_settings()
    client = check_digikey(env_file)
    check_pcn_login(client, args.full_checks)
    check_model()
    check_nexar()

    finish()
    if args.check:
        print("Ready. Start it with: python -m scripts.start_app" + (" --full-checks" if args.full_checks else ""))
        return
    print("Ready. Starting the app.\n")
    from bom_scaffold import ui_server

    ui_server.main(["--port", str(args.port)] + ([] if args.no_open else ["--open"])
                   + (["--full-checks"] if args.full_checks else []))


if __name__ == "__main__":
    main()
