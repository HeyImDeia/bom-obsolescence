"""Workstream 1: application integration, Python coordination and assembly. Stubs only."""
from .contracts import AssessmentContext, BomLine, Outcome, PartResult, RunResult


def coordinate_bom(source_locator: str, context: AssessmentContext) -> RunResult:
    """Future central Python coordinator; see docs/interfaces.md for responsibilities."""
    raise NotImplementedError("The team will implement the Python coordinator")


def assemble_run(
    run_id: str, input_source: str,
    ingestion: Outcome[list[BomLine]], parts: list[PartResult],
) -> RunResult:
    """Keep all lines, sources, partial results and failures together."""
    raise NotImplementedError("The team will implement whole-run assembly")
