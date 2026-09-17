"""Workstream 2: original BOM lines and their identities.

Reading lives in bom_reading.py, column roles in column_mapping.py and identity
rules in identity_rules.py. Supported formats, statuses, issue codes and limits
are documented in docs/bom-ingestion-notes.md.
"""
from .bom_reading import read_bom_file
from .contracts import BomLine, Evidence, IdentityResult, Outcome
from .identity_rules import identify_line


def ingest_bom(source_locator: str) -> Outcome[list[BomLine]]:
    """Read a submitted file while keeping original cells and locations.

    Reads .csv, .tsv, .xlsx and .xlsm (every worksheet). Each BomLine carries
    its raw cells, original headers and column_roles; skipped rows, weak column
    mappings and unreadable input are reported as issues.
    """
    return read_bom_file(source_locator)


def prepare_identity(line: BomLine, evidence: list[Evidence]) -> Outcome[IdentityResult]:
    """Explain possible matches and select an identity only when justified.

    Only accepted column roles are used. A manufacturer part number is resolved
    only with an observed manufacturer; derived manufacturers, distributor-only
    lines, values, descriptions and non-parts stay visible with their reasons.
    """
    return identify_line(line, evidence)
