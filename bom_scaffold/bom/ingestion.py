"""Workstream 2: original BOM lines and their identities.

Reading lives in reading.py, column roles in column_mapping.py and identity
rules in identity_rules.py. Inputs, outputs and hand-offs are described in
docs/bom-ingestion-io-contract.md; rules and limits in docs/bom-ingestion-notes.md.
"""
from .reading import declared_fields as _declared_fields
from .reading import read_bom_file
from ..contracts import BomLine, Evidence, IdentityResult, Outcome, PartIdentity
from .identity_rules import (
    apply_mismatches, confirm_with_lookup, identify_line, lookup_subject_for,
    lookup_subjects as _lookup_subjects, settled_by_lookup as _settled_by_lookup,
    lookup_answered as _lookup_answered,
)


def ingest_bom(source_locator: str) -> Outcome[list[BomLine]]:
    """Read a submitted file while keeping original cells and locations.

    Reads .csv, .tsv, .xlsx, .xlsm, .xls, .xlsb and .ods (every worksheet). Each BomLine carries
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


def apply_identity_mismatches(identity: Outcome[IdentityResult], mismatches: list[str],
                              reported_by: str) -> Outcome[IdentityResult]:
    """Record identity mismatches reported for an original part (Student 3's EvidenceResearchResult).

    Returns a new outcome and never edits the one passed in. A resolved identity
    becomes ambiguous with its candidate kept; every mismatch becomes an issue.
    """
    return apply_mismatches(identity, mismatches, reported_by)


def declared_fields(line: BomLine) -> dict[str, str | None]:
    """The line's own declared values by accepted column role, as raw text.

    For Students 1 and 5 building AssessmentContext from the original line (package, value,
    description...). Absent key: no accepted column; None: empty cell.
    """
    return _declared_fields(line)


def lookup_subject(identity: Outcome[IdentityResult]) -> PartIdentity | None:
    """What Student 3 may look up for this line, or None.

    Resolved lines give their selected MPN. Ambiguous lines whose only doubts are
    the missing manufacturer and/or a part number found in the description, value
    or product-URL cell give the MPN with namespace None (lookup by MPN alone).
    Approved alternates are never given.
    """
    return lookup_subject_for(identity)


def lookup_subjects(identity: Outcome[IdentityResult]) -> list[PartIdentity]:
    """The lookup subjects to try for this line, in order: the MPN, then it without
    bracketed notes.

    The second subject exists because rule 9A keeps a trailing bracket note in the
    candidate (`BAT54C(SOT23-3)`), and the real ordering code may be the base
    (`BAT54C`). Ask the first, then ask the second only while `settled_by_lookup`
    is false (see `bom_scaffold.bom.identity_rules.lookup_subjects`).
    """
    return _lookup_subjects(identity)


def settled_by_lookup(identity: Outcome[IdentityResult]) -> bool:
    """Whether a lookup has done all it can for this line: it resolved, or no
    `lookup_subject` remains (a manufacturer conflict is not settled by a second
    part number)."""
    return _settled_by_lookup(identity)


def lookup_answered(lookup: object) -> bool:
    """Whether a manufacturer lookup reached the source and was answered at all.

    A "no record" answer counts, so `lookup_subjects` may ask the next subject. A
    rate limit, an outage or an authentication failure does not: the search never
    ran, and the service guard has counted it.
    """
    return _lookup_answered(lookup)


def confirm_manufacturer(identity: Outcome[IdentityResult], lookup: Outcome[list[Evidence]],
                         line: BomLine | None = None,
                         *, subject: PartIdentity | None = None) -> Outcome[IdentityResult]:
    """Use the manufacturer named in Student 3's lookup evidence for an MPN-only lookup.

    Returns a new outcome. Exactly one manufacturer for the exact same MPN resolves
    the line. Several resolve it only when exactly one matches a manufacturer named
    in the line's cells (pass the BomLine) or hinted by an MPN prefix rule; otherwise
    they keep it ambiguous. None (or a failed lookup) leaves it ambiguous.

    ``subject`` is the lookup subject the evidence is about; it defaults to
    `lookup_subject` and is passed explicitly for the bracket-note fallback of
    `lookup_subjects`, so the records key on the value that was actually asked for.
    """
    return confirm_with_lookup(identity, lookup, line, subject=subject)
