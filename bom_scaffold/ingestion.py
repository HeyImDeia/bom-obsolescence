"""Workstream 2: original BOM lines and their identities. Stubs only."""
from .contracts import BomLine, Evidence, IdentityResult, Outcome


def ingest_bom(source_locator: str) -> Outcome[list[BomLine]]:
    """Read a submitted file while keeping original cells and locations."""
    raise NotImplementedError("The team will implement BOM ingestion")


def prepare_identity(line: BomLine, evidence: list[Evidence]) -> Outcome[IdentityResult]:
    """Explain possible matches and select an identity only when justified."""
    raise NotImplementedError("The team will implement identity preparation")
