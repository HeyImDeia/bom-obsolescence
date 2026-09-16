"""Workstream 4: replacement research through Alternative Finder. Stub only."""
from .contracts import (
    AlternativeSearchRequest, AlternativeSearchResult, Outcome,
)


def invoke_alternative_finder(request: AlternativeSearchRequest) -> Outcome[AlternativeSearchResult]:
    """Boundary for candidate research and later explanation by the same logical role."""
    raise NotImplementedError("The team will implement the Alternative Finder")
