"""Workstream 3: normal lookups, Evidence Researcher and lifecycle interpretation.

Other workstreams import only from here. The shared DigiKey client and token
store live in ``bom_scaffold.clients`` because W3 and W4 both use them.
Every module in this package is a W3 internal:

- service.py              public functions (lookup, research gate, researcher runner, assessment)
- sources.py              approved source adapter for the Evidence Researcher (DigiKey + PCNs)
- pcn_documents.py        PCN PDF download, text and layout table (pypdf, lazy)
- evidence_records.py     bounded source records and request/record validation
- research_steps.py       the researcher's model-free steps: validation, adapter failures, result assembly
- evidence_researcher.py  Qwen boundary: one tool call, one analysis, one repair
- nimble_researcher.py    the same role on a decision model; benchmark only, nothing installs it
- benchmark.py            the Nimble against Qwen benchmark runs on recorded notices; benchmark only
- pcn_classifier.py       PCN classification call, quote check, end-of-life guard, reporting
- notice_recording.py     test and benchmark support only: record DigiKey answers and notice
                          texts as fixtures, replay them offline (production never imports it)
"""
from .service import (
    assess_lifecycle,
    configure_evidence_researcher,
    digikey_client,
    invoke_evidence_researcher,
    lookup_lifecycle,
    lookup_manufacturers,
    needs_research,
    research_if_needed,
)

__all__ = [
    "assess_lifecycle",
    "configure_evidence_researcher",
    "digikey_client",
    "invoke_evidence_researcher",
    "lookup_lifecycle",
    "lookup_manufacturers",
    "needs_research",
    "research_if_needed",
]
