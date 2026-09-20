Recorded Nexar responses. Request bodies carry one MPN and no credentials;
tokens and headers are never recorded here.

The Nexar evaluation app has a **lifetime** allowance of 10 parts, so Nexar is
a one-shot recording rather than a runtime source. Live calls are blocked
unless `NEXAR_LIVE_CALLS=true` is set deliberately for a single run.

- `similar_parts_cc2400_rtb1.json` - real `supMultiMatch` response, 2026-09-17,
  for `CC2400-RTB1` / Texas Instruments at `limit: 1`. One matched original
  (24 specs, 15 sellers) plus 3 `similarParts`. **Cost: 4 of the 10 lifetime
  parts; 6 remain.** `SupPart.similarParts` takes no arguments, so the count of
  candidates was Nexar's choice, not ours. The `t=` click-tracking token in
  every `clickUrl` is replaced with `REDACTED`; the locator itself is kept.
- `error_part_limit.json` - real refusal from the same account before a Supply
  plan was attached: `You have exceeded your part limit of 0.` Kept as the
  quota-path fixture.
