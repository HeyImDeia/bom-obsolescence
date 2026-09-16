# References and open decisions

All references were reviewed; the image-only design PDF was inspected visually. **These are proposals.** Provider and parser claims remain unverified.

| Reference | Use it for; check before adopting |
|---|---|
| [design choices.pdf](../../../design%20choices.pdf) | D1–D11 overview. Stack selections are proposals. D10 ERP and D11 formal approval/audit workflows remain deferred in both phases. |
| [D1–D2 summary](../../../D1_D2_BOM_ingest_summary%20%281%29.md) | **Reopen ingestion choices.** Compare deterministic, model-assisted and hybrid options. Reported parser accuracy needs a parser and labeled evaluation. |
| [D3, D4.pdf](../../../D3%2C%20D4.pdf) | Lifecycle sources and interpretation. DigiKey and fallbacks are candidates; verify access, terms, coverage, dates and conflicts. W3 owns findings. |
| [D5–7.md](../../../D5-7.md) | Python coordination and specialist roles. The current agreement is Python plus exactly two runtime roles: Evidence Researcher (W3) and Alternative Finder (W4). Frameworks, models, prompts and tools remain open. |
| [D8_D9.pdf](../../../D8_D9.pdf) | Candidate research and comparison proposals. W4 discovers and documents candidates; W5 defines and implements checks. AI cannot override failed checks or grant engineering approval. |
| [mpn_prefix_rules.json](../../../mpn_prefix_rules.json) | 153 entries, 38 manufacturer labels; individual provenance is absent. Check overlaps and aliases. Prefixes are clues, not identity proof. |
| [sami_bom.csv](../../../sami_bom.csv) | 2,511 rows, 21 columns, 46 source filenames. There are 1,152 distinct nonempty raw identifiers versus the summary's 1,144 “unique parts”; the deduplication definition is missing. Original sheet/row locations are absent. |

`bom_pipeline.py` was unavailable in the original recursive search. No parser implementation was inspected. CSV fill-rate/provenance-tag counts matched, but that does not verify values or accuracy. The CSV and JSON are possible starting materials, not automatically trusted truth.

## Evidence needed on Day 1

- W1: feasible UI and runtime choices; integration effort and failure handling.
- W2: representative labeled BOMs, supported formats and identity ambiguities.
- W3: actual source access, coverage, dates, conflicts and unknowns.
- W4: traceable candidate identities, specifications and availability.
- W5: supported categories, application requirements, justified checks and understandable reports.

Preserve raw input and sources. Distinguish source dates from retrieval time, unknown findings from operational failures, and compatibility from availability. Record choices and limitations, then implement within the [shared interfaces](interfaces.md).
