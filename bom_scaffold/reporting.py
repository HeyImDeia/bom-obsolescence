"""Workstream 5: reporting alongside replacement checks. No report is implemented."""
from .contracts import Outcome, RunResult


def render_report(run: RunResult, format_name: str) -> Outcome[str | bytes]:
    """Python builds a report in the format the team selects on Day 1."""
    raise NotImplementedError("The team will implement report generation")
