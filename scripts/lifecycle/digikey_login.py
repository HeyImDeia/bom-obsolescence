"""One-time DigiKey user login (three-legged OAuth) for change-notice (PCN) lookups.

Run from the repository root with -m. The client ID and secret come from
~/.bom-obsolescence.env; the login is saved with the same token store the
lookups read. Nothing secret is printed.

    python -m scripts.lifecycle.digikey_login url
    python -m scripts.lifecycle.digikey_login exchange "<the full address the browser ended on>"

The callback must match the OAuth Callback registered on the DigiKey app exactly.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen

from bom_scaffold.lifecycle.digikey import _load_environment_file
from bom_scaffold.lifecycle.digikey_tokens import DEFAULT_TOKEN_FILE, DigiKeyTokenStore, TokenStoreError

BASE = "https://api.digikey.com/v1/oauth2"


def credentials() -> tuple[str, str]:
    _load_environment_file()
    client_id = os.getenv("DIGIKEY_CLIENT_ID", "").strip()
    client_secret = os.getenv("DIGIKEY_CLIENT_SECRET", "").strip()
    if not client_id or not client_secret:
        sys.exit("DIGIKEY_CLIENT_ID and DIGIKEY_CLIENT_SECRET must be set in ~/.bom-obsolescence.env")
    return client_id, client_secret


def authorize_url(client_id: str, callback: str) -> str:
    query = urlencode({"response_type": "code", "client_id": client_id, "redirect_uri": callback})
    return f"{BASE}/authorize?{query}"


def code_from(address: str) -> str:
    """The one-time code in the address the browser ended on (or the bare code)."""
    query = parse_qs(urlsplit(address.strip()).query)
    return query["code"][0] if query.get("code") else address.strip()


def exchange(client_id: str, client_secret: str, callback: str, code: str) -> dict:
    body = urlencode({
        "code": code, "client_id": client_id, "client_secret": client_secret,
        "redirect_uri": callback, "grant_type": "authorization_code",
    }).encode()
    request = Request(f"{BASE}/token", data=body, headers={
        "Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    try:
        with urlopen(request, timeout=30) as response:
            return json.loads(response.read())
    except HTTPError as exc:
        sys.exit(f"DigiKey refused the code (HTTP {exc.code}). The code is single-use and short-lived: "
                 "run `url` again, sign in again, and paste the new address.")
    except (URLError, ValueError) as exc:
        sys.exit(f"Could not reach DigiKey: {type(exc).__name__}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("step", choices=("url", "exchange"))
    parser.add_argument("address", nargs="?", help="exchange: the full address the browser ended on")
    parser.add_argument("--callback", default="https://localhost")
    args = parser.parse_args()
    client_id, client_secret = credentials()
    if args.step == "url":
        print(authorize_url(client_id, args.callback))
        return
    if not args.address:
        sys.exit("exchange needs the address the browser ended on (it contains code=...)")
    path = Path(os.getenv("DIGIKEY_TOKEN_FILE", "").strip() or DEFAULT_TOKEN_FILE)
    try:
        DigiKeyTokenStore(path).save(exchange(client_id, client_secret, args.callback, code_from(args.address)))
    except TokenStoreError as exc:
        sys.exit(f"{exc.code}: {exc}")
    print(f"Saved the DigiKey login to {path}")


if __name__ == "__main__":
    main()
