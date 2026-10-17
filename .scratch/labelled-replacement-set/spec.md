# Labelled replacement set for the Alternative Finder benchmark

Status: ready-for-agent
Agreed: 2026-10-17 (chat with the user). Glossary: [CONTEXT.md](../../CONTEXT.md). Builds on [alternative-finder-benchmark](../alternative-finder-benchmark/spec.md).

## Problem Statement

The Alternative Finder benchmark measures yield: how many Replacement Candidates survive each Finder Stage. It has no answer key, so it cannot say whether a candidate is a good replacement, and its 28 parts (23 at risk, 5 controls) are too few to read anything per category. On the current recording 20 of 23 at-risk parts get a candidate and none passes its checks, and nothing tells us whether those candidates were right.

## Solution

A labelled set of about 250 parts (about 215 at risk, about 35 healthy controls) recorded and replayed offline like the current set, with an answer key: for each part, a list of Labelled Candidates, each with a **grade** and a **tier**.

- **Grade** (how good a replacement it is):
  - `drop_in`: same package, mounting and pin count, and every key parameter of its category equal or better. DigiKey publishes no pinout, so this is not a checked pin-for-pin match;
  - `functional`: every key electrical parameter equal or better, but the package, mounting or pin count differs;
  - `wrong`: at least one key electrical parameter is worse, or the part is in another category;
  - `unknown`: the candidate publishes no value for a key parameter the original has (a value the original leaves blank asks nothing), the package cannot be compared, or the category has no rule. Left out of precision and recall, and counted.
- **Tier** (where the label comes from, most trusted first):
  1. `notice`: the manufacturer names the part as the successor in an EOL or PCN notice of the original;
  2. `digikey_typed`: DigiKey lists the part as a substitute with a `SubstituteType` (Direct, Mfr Recommended, Similar, Upgrade);
  3. `spec_rule`: any other part in the candidate pool, graded by the rule alone.

The grade always comes from the grading rule, on the original's and the candidate's DigiKey parameters. The tier only records provenance. A `notice` or `digikey_typed` label whose grade comes out `wrong` is kept and listed as a **conflict** in the label report, because the rule or the source is mistaken and only a person can say which.

The benchmark then reports precision and recall per grade, tier, category and model variant, on top of the existing funnel.

## User Stories

1. As a developer, I want about 250 parts across at least 12 categories, so that a result per category rests on more than two parts.
2. As a developer, I want the at-risk parts sampled from DigiKey by lifecycle status and category, not picked by hand, so that the set is not biased towards parts I already know.
3. As a developer, I want every Replacement Candidate the finder proposes to carry a grade from the answer key, so that I can tell a right candidate from a wrong one.
4. As a developer, I want `drop_in` and `functional` graded apart, so that a finder that only proposes functional replacements does not look as good as one that finds drop-ins.
5. As a developer, I want each label's tier, so that recall against manufacturer-named successors is read apart from recall against DigiKey's own list, which the finder also reads.
6. As a developer, I want conflicts between a trusted source and the grading rule listed, so that I can check the rule against the manufacturer.
7. As a developer, I want precision and recall at the finder cap (8) and at the integration cap (3), so that I see what ranking costs.
8. As a developer, I want the agreement between the W5 checks' verdict and the label's grade, so that the checks themselves are measured once the original's parameters reach them.
9. As a developer, I want the recording made in resumable runs that respect DigiKey's daily limit and the change-notice quota, so that a 250-part recording can take several days without starting over.
10. As a developer, I want the recording to stay small enough to commit, so that the benchmark still runs the same on every machine.

## Implementation Decisions

- **Grading rule** in `bom_scaffold/alternatives/labels.py` (benchmark support, nothing in production imports it). Key parameters are listed per category in one readable table: for each DigiKey leaf category or category family, the parameter ids or names that decide `drop_in`, which ones are package parameters, and the direction "better" goes for each (higher, lower, wider range, equal). Values are parsed from DigiKey `Parameters` (`ValueText`). The rule is written apart from `check_candidate`; it may share a value parser, never the verdict, so the benchmark does not grade the checks with their own logic.
- **Candidate pool** per part: every Replacement Candidate any model variant produced after merge, every DigiKey Substitute, every product the parametric searches returned, and every successor named in the notices. Recall is measured against the `drop_in` and `functional` labels in this pool (pooled evaluation), not against every part in existence. The report says so.
- **Labels** live in `tests/data/alternatives/labels.json`, readable and diffable: per part, its Labelled Candidates (`mpn`, `manufacturer`, `grade`, `tier`, `basis`: the parameters that decided the grade), and the conflicts. A command builds it offline from the recording; the label file is never edited by hand. A correction goes into the rule or into a small `label_overrides.json` with a reason per entry.
- **Sampling** (`scripts/alternatives/sample_parts.py`, live, run once): for each category in a fixed list, a DigiKey keyword search filtered by lifecycle status, taking the status ids from the response's `FilterOptions` (never invented). Statuses: Obsolete, Last Time Buy, Not For New Designs, Discontinued at DigiKey. Controls come from the same categories with status Active. A sampled part is kept only if it publishes its package and every key parameter of its category but at most one (some never apply: a fixed regulator has no maximum output voltage). DigiKey refuses a page past its first 300 results, so each draw comes from the first 300 of its search, at a seeded offset: a bias towards what DigiKey lists first. Sampling is deterministic given the saved search answers, and each part's `why` says how it was drawn. The 28 current parts stay in the set; drawn parts wait in `parts_drawn.json` until they are recorded, then move into `parts.json`.
- **Recording at scale** extends `scripts/alternatives/record.py`: `--digikey-budget N` and `--notice-budget N` stop the run cleanly once spent; the next run resumes. Parts with no lifecycle in `runs/` get one full `lookup_lifecycle` each, spending one change-notice call (50 per window, shared by the team). The label pool's missing ProductDetails (Substitutes and notice successors carry no parameters) are recorded by a separate `--labels` pass, like `--oracle` today.
- **Storage:** 28 parts take 6.2 MB today, so 250 would take about 45 MB raw. Part and category fixtures are stored gzipped (`*.json.gz`) and replay reads both forms. `labels.json` and `parts.json` stay plain. The budget in `record.py` applies to the compressed size.
- **Benchmark scoring:** `run_benchmark` loads `labels.json` when present and adds, per row: candidates by grade at the finder cap and the integration cap, precision (`drop_in` alone, `drop_in` + `functional`), recall per tier, and the W5 verdict against the grade. Totals per scenario, model variant, role and category. Results `VERSION` 4.

## Testing Decisions

- The grading rule is tested on hand-made parameter sets per category family: equal parts, a better and a worse value, a different package, a missing value, another category.
- The label builder and the scoring are tested through their public entry points on a small hand-made recording, like the current benchmark tests. No test touches the network.
- Sampling is tested on a saved search answer, including a part dropped for a missing key parameter.
- Existing benchmark and recording tests keep passing; the 28-part recording keeps replaying with no gap after the move to gzip.

## Out of Scope

- Manual review of labels (the user chose automatic tiers). Conflicts are listed for a person to look at but nothing waits on them.
- Improving the finder or the checks. The known cause of zero Passed Candidates (the original's parameters never reach `check_candidate`) is a separate fix; the labels measure it once it lands.
- Candidates outside the pool (parts no source returned).
- Datasheets beyond DigiKey parameters (pinout diagrams, application circuits).
