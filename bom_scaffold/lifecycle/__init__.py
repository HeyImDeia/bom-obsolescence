"""Workstream 3: normal lookups, Evidence Researcher and lifecycle interpretation.

Other workstreams import only from here, except for ``digikey``: that module is
the one shared DigiKey client, imported directly by W4's alternative finder as
well. Every other module in this package is a W3 internal:

- service.py              public functions (lookup, research gate, researcher runner, assessment)
- digikey.py              shared DigiKey HTTP client (app login for lookups and
                          searches, user login for PCNs)
- digikey_tokens.py       stored DigiKey user login, refreshed on demand
- sources.py              approved source adapter for the Evidence Researcher (DigiKey + PCNs)
- pcn_documents.py        PCN PDF download, text and layout table (pypdf, lazy)
- evidence_records.py     bounded source records and request/record validation
- evidence_researcher.py  Qwen boundary: one tool call, one analysis, one repair
- pcn_classifier.py       PCN classification call, quote check, end-of-life guard, reporting
"""
from .service import (
    assess_lifecycle,
    configure_evidence_researcher,
    invoke_evidence_researcher,
    lookup_lifecycle,
    needs_research,
    research_if_needed,
)

__all__ = [
    "assess_lifecycle",
    "configure_evidence_researcher",
    "invoke_evidence_researcher",
    "lookup_lifecycle",
    "needs_research",
    "research_if_needed",
]
