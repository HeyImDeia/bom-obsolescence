# Open issues (W3 lifecycle)

Found in the live 20-part run of 2026-09-18 (`lookup_lifecycle` → `invoke_evidence_researcher` with Qwen3-8B-AWQ → `assess_lifecycle`).

## 1. Change-notice (PCN) lookups are blocked: no user login for the current DigiKey app

**Status:** blocked until tomorrow, needs the friend who owns the DigiKey app.

- `.bom-obsolescence.env` now holds a friend's DigiKey client ID and secret (the previous app's PCN quota is used up: 50 calls, resets at an unknown time).
- The saved user login (`~/.bom-obsolescence-digikey-tokens.json`) belongs to the **old** app, so every change-notice call returns 401 → `digikey_authentication_failed`. The researcher's search turns that into `evidence_researcher_tool_failed` and the outcome becomes `partial` for every part that has a DigiKey record.
- Effect: Qwen has not yet read a single real change notice, so the PCN path and `pcn_classifications` are untested against live data.

**To do**
1. On the friend's DigiKey app, set OAuth Callback to exactly `https://localhost`. Check whether change notices need **Reference APIs** ticked (unconfirmed).
2. `python -m scripts.lifecycle.digikey_login url`, open the link, sign in as the app owner, copy the full address the browser ends on.
3. `python -m scripts.lifecycle.digikey_login exchange "<that address>"` (code is single-use and short-lived).
4. Re-run the 20 parts; check a PCN call for NE555P returns notices.

Change-notice answers are now cached per client, so a part's lookup and research share one call (the endpoint allows only 50). This holds only when both use the same client: the smoke scripts now use the lookup's shared one; any other runner must do the same.

## 2. Qwen fails deterministically on an ambiguous part (AMS1117-3.3)

With no source records, Qwen copies the lookup issue code `digikey_product_ambiguous` into `identity_mismatches` (7 of 8 tries; the field must hold only supplied mismatch record IDs, here none). The one repair attempt repeats the mistake, so the researcher returns `evidence_researcher_output_invalid`. Prompt-sensitive: a different question list returned `[]` once.

## 3. `assess_lifecycle` reports `complete` for partial inputs

With lookup and research both `partial` (including a rejected-credentials error), the assessment status is `complete`. Follows the docstring (only failed inputs lower it) but hides degraded results.

## 4. Noisy model output

Raw keys in `missing_information` (`lifecycle_status`, `manufacturer_lifecycle_declaration`), the lookup's own message repeated as an unresolved question, and gap wording that varies between parts; 8–16 issues per part.

## Fixed since the run

- `Discontinued at DigiKey` spelling (LTC1050CN8) and the doubled change-notice calls.
- Request size (ATMEGA168-20PU): the 14,000-character budget counted each evidence record three times (known_evidence, lookup.value, lookup.evidence); it now counts what the model sees. Untested: a request whose unique evidence nears 14,000 characters plus the source records may exceed the T4's 8,192-token window.

## Not covered

No Not-For-New-Designs part beyond the sample file, and no Last Time Buy part, turned up at DigiKey among about 130 tried. One run only, so run-to-run change is unmeasured.
