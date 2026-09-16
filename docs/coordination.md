# Working together

**Every student writes code, tests and integrates it.** Start coding on Day 1. AI development help is allowed; students must understand and check its output.

## Who builds what?

| Owner | Builds | Branch |
|---|---|---|
| W1 Application and integration | Submission/results UI, Python coordinator, shared integration | `core-integration` |
| W2 BOM input and identity | File reading, original rows, part identities and ambiguity | `bom-ingestion` |
| W3 Lifecycle investigation | Normal lookups, Evidence Researcher, lifecycle findings for original parts and candidates | `lifecycle-evidence` |
| W4 Replacement research | Alternative Finder; candidate identities, specifications, sources and availability | `alternative-assessment` |
| W5 Replacement checks and reporting | Exact/numeric checks, assessments, explanations and reports | `user-workflow-reporting` |

Branch names stay. W5 defines application requirements; W1 collects them. W4 supplies candidates to W5. W1 coordinates integration and changes, without choosing everyone's implementation.

Python coordinates exactly two runtime roles: **Evidence Researcher** (W3) and **Alternative Finder** (W4). Development AI adds no runtime roles. Agents cannot override failed Python checks; assessments are not engineering approval.

## Start and integrate

No baseline commit existed when inspected. Commit this scaffold before branching. From the agreed baseline, run `git switch -c <their-branch>`. Preserve local changes; agree reviews with W1.

- **Day 1:** compare options, narrow scope, confirm contracts, begin coding.
- **Day 2:** implement, test and connect components.
- **Day 3:** demonstrate the runnable prototype and document limitations.
- **Next twenty days:** improve coverage and quality. D10–D11 remain deferred.

## Revise a contract

1. Explain the research finding.
2. Identify affected producers and consumers.
3. Propose the smallest change with an illustrative example.
4. Agree with affected owners; W1 coordinates.
5. Update [contracts](contracts.md), [interfaces](interfaces.md) and affected branches together.

Handoff: branch, supported scope, checked outcomes, sources, uncertainty and remaining limitations.
