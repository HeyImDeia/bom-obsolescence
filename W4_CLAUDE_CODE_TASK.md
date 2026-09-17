# Task: implement the W4 Alternative Finder

You are implementing Student 4's component of the BOM obsolescence prototype in this repo. The design is already decided. Your job is to build it, test it, and report back after each milestone.

## Read first, in this order

1. `alternative_finder_architecture.md`: the design. Follow it. If something in it looks wrong, stop and ask instead of redesigning.
2. `bom_scaffold/contracts.py`, `docs/contracts.md`, `docs/interfaces.md`
3. `briefs/04-alternative-assessment.html`
4. `w4_model_eval.py`: shows why the model is constrained the way it is. Its validators are reusable.

## Ground rules

- **Branch:** `alternative-assessment`. Only touch W4 code plus the additive changes listed below.
- **Contracts are TypedDicts.** Return plain dicts with exactly the contract's field names. Contract changes follow `docs/coordination.md`: stop and ask the user.
- **Stack:** Python 3.11+, standard library first (`urllib`, `json`, `sqlite3`, `concurrent.futures`, `unittest`), matching the scaffold and `digikey.py`. Ask before adding any dependency.
- **Secrets:** read from the environment or `~/.bom-obsolescence.env`. Never print, log or commit them, never put them in fixtures or error messages, never ask the user to paste a key into the chat.
- **Network:** one MPN per request, never a whole BOM. Cache every response. The Nexar part quota is small, so no loops of live Nexar calls. Ask before any batch run.
- **Model rules (non-negotiable, from the eval):**
    - the model never calls the APIs, Python does
    - every model call uses strict JSON-schema structured output
    - any identifier the model outputs is a schema enum or key built from known values, or it is verified verbatim against source text
    - the model makes no pass/fail decision and sets no flag
    - if the model fails or a validator rejects its text, use a Python template and add an `operational` issue. Never drop a candidate because the model failed.
- **Unknown is not a mismatch.** An empty search (`complete`, zero candidates) is not a failed search (`failed`).
- **Not in scope:** W5's comparator (`check_candidate`), ERP approved parts, reporting, UI.

## Setup

1. `git fetch origin` then `git checkout alternative-assessment`
2. Bring in W3's DigiKey client without the rest of his branch: `git checkout origin/lifecycle-evidence -- bom_scaffold/digikey.py`. Check the path exists on that branch first and tell the user if it doesn't.
3. The user fills `~/.bom-obsolescence.env` (outside the repo) with:
    ```
    DIGIKEY_CLIENT_ID=
    DIGIKEY_CLIENT_SECRET=
    DIGIKEY_ACCOUNT_ID=
    DIGIKEY_SANDBOX=true
    NEXAR_CLIENT_ID=
    NEXAR_CLIENT_SECRET=
    VLLM_BASE_URL=http://127.0.0.1:8000/v1
    VLLM_MODEL=Qwen/Qwen3-8B-AWQ
    ```
    `digikey.py`'s loader only accepts `DIGIKEY_*` names. Load the Nexar and vLLM keys with a separate small loader in W4 code. Don't change W3's whitelist.
4. Add `.bom-obsolescence.env.example` (empty values) and `.gitignore` entries for the cache database and local env files.
5. **Model endpoint:** vLLM, OpenAI-compatible, running on Lightning and reached through an SSH port forward so `VLLM_BASE_URL` works locally. Send `chat_template_kwargs: {"enable_thinking": false}` and `response_format` with `json_schema` and `strict: true`. Context is 8,192 tokens and the server handles one request at a time. Unit tests must pass without it.

## Milestones

Stop after each one: run the tests, then give the user a short summary of what works and what doesn't.

### M1: Nexar client, `bom_scaffold/nexar.py`

- Client-credentials token from `https://identity.nexar.com/connect/token`, cached in memory until shortly before expiry. Never written to disk.
- GraphQL POST to `https://api.nexar.com/graphql/`
- Errors in the same style as `DigiKeyError`, with stable codes: `nexar_authentication_failed`, `nexar_rate_limited`, `nexar_quota_exceeded`, `nexar_unavailable`, `nexar_response_invalid`, `nexar_no_record`. No secrets in messages.
- `similar_parts(mpn, manufacturer, limit)` returns the raw payload. Check field names against the live schema before writing the query. Request only what the architecture needs: MPN, manufacturer, specs, lifecycle if exposed, offer inventory.
- Tell the user before the first live query that returns parts, since it spends quota. One smoke call only.

### M2: DigiKey additions, in `bom_scaffold/digikey.py` (additive only)

- Methods for Substitutions, keyword search with parametric filters, and whatever returns a category's filter options
- Take paths and request bodies from DigiKey's Product Information V4 swagger, don't guess. Existing methods and error behavior stay unchanged.
- The sandbox returns static sample data. Use it to confirm response shapes, not candidate quality.

### M3: cache, `bom_scaffold/w4_cache.py`

- SQLite keyed by (source, operation, normalized query), storing raw JSON, status, error code, `retrieved_at`
- TTL per operation: stock 1 day, specs and crosses 30 days, failures 10 minutes

### M4: discovery in Python, `bom_scaffold/alternatives.py` plus a helper module

- Entry validation, PCN successor verification (accepting successor MPNs as a parameter; the model hook comes in M5), crosses run concurrently, parametric search executed from given filters, merge and rank, evidence builder, deterministic `candidate_id`
- Status and issue mapping exactly as in the architecture's Output table

### M5: model layer, `bom_scaffold/w4_model.py`

- Standard-library HTTP client for vLLM chat completions
- Calls: `extract_successors`, `choose_parametric_filters`, `explain_candidates`, `explain_near_misses`. Each builds its schema from known values (PCN evidence ids, DigiKey filter ids, candidate ids as keys).
- Validators, ported from `w4_model_eval.py`: mistyped-ID check, numbers-not-in-evidence check, approval-wording check (add "suitable replacement"), verbatim check for successor MPNs

### M6: `invoke_alternative_finder(request)` end to end

- First pass and near-miss pass (the near-miss pass runs when the request carries `candidates` and `checks`)
- Add `python -m bom_scaffold.w4_smoke --mpn <MPN> --manufacturer <name>` that prints a readable trace: which stages ran, per-source status, candidates, issues. DigiKey sandbox by default.

## Tests

Use `unittest`, no network. Record real sandbox responses once into `tests/fixtures/` (strip tokens and headers), then cover:

- successor named and verified: one candidate, crosses skipped
- successor named but not verbatim in the text, or lookup mismatch: rejected, cascade continues
- both sources return crosses: overlap ranks first, `found_by` correct
- one source fails: `partial`, the other source's results kept
- every source fails: `failed`
- zero candidates: `complete` with an explanation
- model output with an unknown key, a mistyped MPN, an invented number, or approval wording: rejected, template used, issue recorded
- model endpoint down: candidates still returned, `partial`
- near-miss pass: explanations never contradict `checks_failed`
- result dicts use exactly the contract field names

## Real test parts

Two real BOMs are in `tests/fixtures/boms/`. W4 receives resolved identities (W2 resolves BOM rows), so use these as identities for W4 tests and smoke runs. Don't write a BOM parser here.

| MPN | Manufacturer | Why it's useful |
|---|---|---|
| `CC2400-RTB1` | Texas Instruments | RF transceiver IC, plausible lifecycle risk. First real smoke test for PCN successor and crosses. Verify its status, don't assume it. |
| `GRM1885C1H330GA01D` | Murata | BOM's Mouser number is the old series name `81-GRM39C330G50`, and the Specs column gives requirements (`>= 50V, <= 2%`). Good for parametric filter mapping. |
| `GRM188R71A684KA61D` | Murata | Mouser number ends `KA1D` vs MPN `KA61D`. Suffix mismatch test. |
| `MCP23S17-E/SS` | Microchip | Slash in the MPN (URL encoding), written `MCP23S17E/SS` in the description |
| `ERJ-3EKF5100V` | Panasonic | Only a Mouser number (`667-ERJ-3EKF5100V`) in the BOM, a distributor-to-MPN case |
| `LQG15HS5N6S02D` | Murata | Inductor with `300MA` in the description, unit alias case |
| `CONREVSMA003.031` | Connector City | Dots in the MPN, likely poor source coverage. Tests the empty-result path. |

Mouser numbers appear in both files, but Mouser is not a W4 source.

## Done when

- all tests pass offline
- the smoke run works against the DigiKey sandbox and the vLLM endpoint
- a short W4 handoff note in `docs/`: supported scope, what's verified live vs sandbox-only, known limits, questions for W3 and W5
- no secrets anywhere in git history (check `git log -p` before any push)

## Ask the user before

- changing contracts, W3's code behavior, or other students' files
- any live Nexar call beyond the single smoke call
- adding a dependency
- switching DigiKey from sandbox to production
- pushing to the remote
