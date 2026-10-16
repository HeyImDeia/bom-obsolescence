"""The oracle: the best answers the finder's model could give, built without labels.

Benchmark and test support; nothing in production imports this module. The oracle
stands in for the model client and answers its two search questions from data the
recording already holds:

- filters: for every filter the finder offers, the value the original part itself
  publishes for that parameter in its ProductDetails, when that value is among the
  ones offered. A value pruned before the offer cannot be chosen, so a loss that
  stays under the oracle points at the data or at option pruning, not at the model.
- successors: every part number found in the change-notice text, apart from the
  original's own. Dates and values with a unit (3.3V, 2.4GHz) are not part
  numbers and are left out.

Both answers go through the finder's own Python verification, as Qwen's do. The
oracle writes no explanation: that call fails, and the finder keeps its templates.
"""
from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any

from ..clients.model_client import ModelClientError
from ..contracts import Evidence
from .model import _identifier_tokens
from .discovery import normalize_mpn


NAME = "oracle"
NO_TEXT = "w4_oracle_writes_no_text"
# Tokens that mix letters and digits but name no part: notice and status dates
# (20/Aug/2008, 2027-07-29T05) and values with a unit (3.3V, 2.4GHz).
_NOT_A_PART = re.compile(
    r"^\d{1,2}/[A-Za-z]{3,9}/\d{2,4}$|^\d{4}-\d{2}-\d{2}(T\d{2})?$|^\d+(\.\d+)?[A-Za-z]{1,3}$"
)
# DigiKey's placeholder for "no published value" (ValueText "-").
_PLACEHOLDERS = {"", "-", "--"}


def published_values(product_details: Mapping[str, Any] | None) -> dict[str, str]:
    """ParameterId to ValueId, as the original's ProductDetails publishes them."""
    product = (product_details or {}).get("Product") or {}
    return {
        str(parameter["ParameterId"]): str(parameter["ValueId"])
        for parameter in product.get("Parameters") or []
        if parameter.get("ParameterId") is not None
        and parameter.get("ValueId") is not None
        and str(parameter.get("ValueText") or "").strip() not in _PLACEHOLDERS
    }


def notice_part_numbers(text: str, *, original: str) -> list[str]:
    """Every part number in a notice's text, in order, without the original's own."""
    found: list[str] = []
    for token in _identifier_tokens(text):
        if _NOT_A_PART.match(token) or normalize_mpn(token) == normalize_mpn(original):
            continue
        if token not in found:
            found.append(token)
    return found


class OracleModel:
    """Stands in for the model client with the oracle's answers."""

    model = NAME

    def __init__(
        self, *, original: str, published: Mapping[str, str], evidence: Sequence[Evidence]
    ) -> None:
        self._original = original
        self._published = dict(published)
        self._claims = {
            record["evidence_id"]: record.get("claim") or ""
            for record in evidence
            if isinstance(record, dict) and record.get("evidence_id")
        }

    def complete_json(
        self, messages: Any, *, schema: Mapping[str, Any], schema_name: str, max_tokens: int = 1200
    ) -> Any:
        if schema_name == "w4_filters":
            return {"filters": self._filters(schema)}
        if schema_name == "w4_successors":
            return {"successors": self._successors(schema)}
        raise ModelClientError(NO_TEXT, "The oracle chooses filters and successors only.")

    def _filters(self, schema: Mapping[str, Any]) -> dict[str, list[str]]:
        offered = schema["properties"]["filters"]["properties"]
        return {
            parameter_id: [
                value_id for value_id in option["items"]["enum"]
                if value_id == self._published.get(str(parameter_id))
            ]
            for parameter_id, option in offered.items()
        }

    def _successors(self, schema: Mapping[str, Any]) -> list[dict[str, str]]:
        # The notice ids offered are the schema's enum: answer for exactly those.
        offered = schema["properties"]["successors"]["items"]["properties"]["evidence_id"]["enum"]
        return [
            {"mpn": mpn, "evidence_id": evidence_id}
            for evidence_id in offered
            for mpn in notice_part_numbers(self._claims.get(evidence_id, ""), original=self._original)
        ]
