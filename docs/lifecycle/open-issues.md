# Open issues (W3 lifecycle)

From the live runs of 2026-09-18 and 2026-09-19 (see [live-runs.md](live-runs.md)):
`lookup_lifecycle` → `invoke_evidence_researcher` with Qwen3-8B-AWQ → `assess_lifecycle`.

## 1. Fixes not yet checked live

Made offline on 2026-09-19 with the T4 shut down; covered by unit tests only.

- **LM386N-1/NOPB (reinstatement notice).** End-of-life words in a sentence that reinstates
  devices are no longer a Python EOL signal, and the prompt asks for `unclear` on such a
  notice. Whether Qwen follows the prompt is unmeasured; if it still answers `end_of_life`,
  the part stays EOL/High (Python never lowers a model's EOL).
- **Request size.** The 14,000-character budget now counts the evidence the model sees, but a
  request whose unique evidence nears that budget, plus the source records, may still exceed
  the T4's 8,192-token window.

## 2. End-of-life word guard may be too broad

In run 2 the guard turned four model answers into `unclear` (routine or design change, where
the notice text contains "discontinu" or DigiKey's type is EOL). Two of the four look like
notices that only mention discontinuance in passing. 6 of 20 parts came back ACTIVE/Medium
only because a notice was `unclear`; 4 more had partial research from unreadable notices.

## 3. Remaining output noise

Gap wording still varies between parts, and a part can carry many issues (8 to 16 in the
first run, before bare field names and repeated lookup messages were dropped).

## 4. DigiKey change-notice quota

The change-notice endpoint allows 50 calls per window, and about 43 were used on 2026-09-19.
Change-notice answers are cached per client, so a part's lookup and research share one call.
This holds only when both use the same client (`_default_digikey_client`). The smoke scripts
and `scripts/lifecycle/live_e2e.py` do; any other runner must do the same.

## Not covered

No Not-For-New-Designs part beyond the sample file, and no Last Time Buy part, turned up at
DigiKey among about 130 tried. One run per part list only, so run-to-run change is unmeasured.

## Fixed

- `assess_lifecycle` said `complete` when the lookup or research was `partial`; it is now
  `partial` (research skipped on purpose after a complete lookup still counts as complete).
- Bare field names (`lifecycle_status`, `manufacturer_lifecycle_declaration`) and repeats of a
  lookup issue's message are no longer reported as research gaps.
- Change-notice login for the new DigiKey app (the 2026-09-19 runs read real notices).
- `Discontinued at DigiKey` spelling (LTC1050CN8) and the doubled change-notice calls.
- AMS1117-3.3: Python builds `identity_mismatches`; Qwen no longer returns it (8 of 8 tries
  complete live). The assessment stays `partial` because the lookup failed (ambiguous part).
- ATMEGA168-20PU: the request-size budget counted each evidence record three times.
