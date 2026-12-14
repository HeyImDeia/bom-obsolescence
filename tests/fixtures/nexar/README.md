# Nexar Fixtures

Recorded Nexar Supply responses with no tokens, headers, or credentials. Live Nexar calls stay off unless `NEXAR_LIVE_CALLS=true` because evaluation apps have a 10-part lifetime quota.

- `similar_parts_cc2400_rtb1.json`: `supMultiMatch` response (2026-09-17) for `CC2400-RTB1` (Texas Instruments) with 1 matched part and 3 `similarParts`. Tracking tokens (`t=`) in `clickUrl` are replaced with `REDACTED`.
- `error_part_limit.json`: Quota-exceeded refusal (`You have exceeded your part limit of 0.`) used to test limit handling.
