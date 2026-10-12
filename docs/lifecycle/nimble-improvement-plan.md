# Nimble development after the two-run benchmark

The user accepted the current benchmark evidence as enough to prioritize Nimble.
The next work replaces Qwen in the Evidence Researcher first. The Alternative
Finder keeps Qwen, its prompts, source search, explanation logic and cache.
The full three-run comparison is no longer the immediate development target.
See [the saved results](nimble-benchmark-quarter-run.md) for the measurements
and their limits. Those results describe the classifier before these changes.

## Implemented first step

The UI installs `NimbleResearcher` using independent `NIMBLE_*` settings. Python
continues to own source calls, evidence records and final lifecycle risk. The
setup helper checks Nimble and Qwen separately, and the SSH helper forwards both
ports. No Qwen fallback is installed for the researcher.

Quote selection now sends one group of at most 25 candidate sentences per request,
plus a `none` option. Previously, every group went into a single request and every
field saw the whole schema. The new requests omit other groups' candidates while
retaining the original notice state and the comparison of group winners. This
addresses prompt size for long notices such as `SYST-02AMFX809`; it is not yet a
measured improvement in category accuracy or quote quality. More HTTP requests can
increase latency. The end-of-life guard, quote-verification requirement and labels
are unchanged.

## Next measured changes

1. Recheck quote selection on `SYST-02AMFX809` and `RAA-A-25-0001`, plus successful
   long notices as controls. Use Nimble alone with the existing weights. Record
   candidate coverage, quote acceptance, request size and time before changing
   prompts again. Do not rerun Qwen or resume the stopped third run.
2. Diagnose `PTN-SIL-015-2026-REV-0`, where Nimble misses discontinuance amid process
   changes. Evaluate a separate typed discontinuance question against true EOL,
   reinstatement and planted-instruction cases before adopting it.
3. Review the shared guard's four false alarms from the saved report. Keep the
   two absolute safety rules; do not relax the guard for a single diagnostic case.
4. Measure supporting quote quality, not only verbatim matching. Keep the current
   labels fixed. Any new labels remain work for Opus 5.5, as the user requested.

Keep development cases distinct from an untouched evaluation set. Repeating the
same diagnostic sample can show regressions but cannot prove general accuracy.
No new live benchmark or paid GPU session was started for this implementation.
