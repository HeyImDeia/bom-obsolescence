"""Internal, bounded source records. Nothing in this module changes contracts.py."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import date, datetime
import json
import re
from typing import TYPE_CHECKING, Any, Literal, TypedDict, cast
from urllib.parse import urlsplit

from ..contracts import Evidence, EvidenceResearchRequest, PartIdentity

if TYPE_CHECKING:
    from .pcn_classifier import PcnNotice


MAX_RECORDS = 8
MAX_QUESTIONS = 4
TOOL_NAME = "search_approved_lifecycle_sources"


class SourceRecord(TypedDict):
    record_id: str
    subject: PartIdentity
    claim: str
    source_locator: str
    publisher: str | None
    retrieved_at: str
    published_on: str | None
    effective_on: str | None
    limitations: list[str]
    authority: Literal["manufacturer", "authorized_distributor", "distributor"]
    # Tool-extracted facts, never model classifications. Unknown stays unknown.
    category: Literal["lifecycle", "availability", "specification", "unspecified"]
    lifecycle_status: str | None


@dataclass
class SourceBatch:
    records: list[SourceRecord] = field(default_factory=list)
    failure_codes: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    # Change notices for the separate classification call; they become records only after it.
    notices: list[PcnNotice] = field(default_factory=list)


def object_schema(properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "object", "properties": properties,
            "required": list(properties), "additionalProperties": False}


def string_schema(length: int, *, nullable: bool = False) -> dict[str, Any]:
    return {"type": ["string", "null"] if nullable else "string",
            "minLength": 1, "maxLength": length}


def list_schema(items: dict[str, Any], maximum: int) -> dict[str, Any]:
    return {"type": "array", "items": items, "maxItems": maximum}


IDENTITY_SCHEMA = object_schema({
    "kind": {"type": "string", "enum": ["mpn", "distributor", "other"]},
    "value": string_schema(160), "namespace": string_schema(160, nullable=True),
})
SOURCE_SCHEMA = object_schema({
    "record_id": string_schema(40), "subject": IDENTITY_SCHEMA,
    "claim": string_schema(800), "source_locator": string_schema(2048),
    "publisher": string_schema(160, nullable=True),
    "retrieved_at": string_schema(40),
    "published_on": string_schema(40, nullable=True),
    "effective_on": string_schema(40, nullable=True),
    "limitations": list_schema(string_schema(240), 6),
    "authority": {"type": "string", "enum": [
        "manufacturer", "authorized_distributor", "distributor"]},
    "category": {"type": "string", "enum": [
        "lifecycle", "availability", "specification", "unspecified"]},
    "lifecycle_status": string_schema(80, nullable=True),
})
EVIDENCE_SCHEMA = object_schema({
    **{key: value for key, value in SOURCE_SCHEMA["properties"].items()
       if key not in {"record_id", "authority", "category", "lifecycle_status"}},
    "evidence_id": string_schema(100),
})
ISSUE_SCHEMA = object_schema({
    "kind": {"type": "string", "enum": ["input", "uncertainty", "unsupported", "operational"]},
    "code": string_schema(100), "message": string_schema(800), "scope": string_schema(240),
    "source_location": string_schema(2048),
    "evidence_ids": list_schema(string_schema(100), 16),
})
ISSUE_SCHEMA["required"] = ["kind", "code", "message", "scope"]
OUTCOME_SCHEMA = object_schema({
    "status": {"type": "string", "enum": [
        "complete", "partial", "failed", "unsupported", "not_attempted"]},
    "value": {**list_schema(EVIDENCE_SCHEMA, MAX_RECORDS), "type": ["array", "null"]},
    "issues": list_schema(ISSUE_SCHEMA, 12),
    "evidence": list_schema(EVIDENCE_SCHEMA, MAX_RECORDS),
})
REQUEST_SCHEMA = object_schema({
    "subject": IDENTITY_SCHEMA, "lookup": OUTCOME_SCHEMA,
    "known_evidence": list_schema(EVIDENCE_SCHEMA, MAX_RECORDS),
    "questions": list_schema(string_schema(240), MAX_QUESTIONS),
})


def validate_shape(value: Any, schema: dict[str, Any], path: str = "output") -> None:
    """Validate the small JSON Schema subset used here, also offline (no dependency)."""
    expected = schema["type"]
    types = expected if isinstance(expected, list) else [expected]
    actual = ("null" if value is None else "boolean" if type(value) is bool else
              "integer" if type(value) is int else "string" if isinstance(value, str) else
              "array" if isinstance(value, list) else "object" if isinstance(value, dict) else "invalid")
    if actual not in types:
        raise ValueError(f"{path}: wrong type")
    if "enum" in schema and value not in schema["enum"]:
        raise ValueError(f"{path}: invalid choice")
    if actual == "object":
        properties = schema["properties"]
        if not set(schema["required"]).issubset(value) or set(value) - set(properties):
            raise ValueError(f"{path}: invalid fields")
        for key, item in value.items():
            validate_shape(item, properties[key], f"{path}.{key}")
    elif actual == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema["maxItems"]:
            raise ValueError(f"{path}: invalid list size")
        for item in value:
            validate_shape(item, schema["items"], f"{path}[]")
    elif actual == "string":
        if not value.strip() or len(value) > schema.get("maxLength", 240):
            raise ValueError(f"{path}: invalid string size")


def parse_json(raw: Any) -> Any:
    def pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in items:
            if key in result:
                raise ValueError("Duplicate JSON key")
            result[key] = value
        return result

    def invalid_constant(_: str) -> None:
        raise ValueError("Non-finite JSON number")

    if not isinstance(raw, str) or len(raw) > 100_000:
        raise ValueError("Missing or oversized JSON")
    try:
        return json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)
    except (ValueError, RecursionError) as exc:
        raise ValueError("Invalid JSON") from exc


def validate_dates(record: dict[str, Any]) -> None:
    for key in ("retrieved_at", "published_on", "effective_on"):
        value = record[key]
        if value is None:
            continue
        if key != "retrieved_at" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            date.fromisoformat(value)
        else:
            if "T" not in value or datetime.fromisoformat(value).utcoffset() is None:
                raise ValueError("Dates must use ISO 8601; timestamps need a timezone")


def validate_url(url: str, approved_hosts: frozenset[str]) -> None:
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in approved_hosts
            or parsed.username is not None or parsed.password is not None
            or parsed.port not in (None, 443) or parsed.fragment
            or re.search(r"[\s\\\x00-\x1f\x7f]", url)):
        raise ValueError("Source URL is not approved")


def validate_request(raw: Any) -> EvidenceResearchRequest:
    validate_shape(raw, REQUEST_SCHEMA, "request")
    request = cast(EvidenceResearchRequest, deepcopy(raw))
    subject = request["subject"]
    if subject["kind"] in ("mpn", "distributor") and not subject["namespace"]:
        raise ValueError("Identity namespace is required")
    lookup = request["lookup"]
    if (lookup["status"] in ("complete", "partial")) != (lookup["value"] is not None):
        raise ValueError("Lookup value is inconsistent with status")
    seen: dict[str, Evidence] = {}
    for item in request["known_evidence"] + lookup["evidence"] + (lookup["value"] or []):
        validate_dates(dict(item))
        if item["subject"] != subject:
            raise ValueError("Prior evidence subject differs from request")
        previous = seen.get(item["evidence_id"])
        if previous is not None and previous != item:
            raise ValueError("Prior evidence ID has conflicting content")
        seen[item["evidence_id"]] = item
    # The same record usually arrives as known_evidence, lookup.value and
    # lookup.evidence, but the model is shown it once: budget what it sees.
    seen_by_model = {"subject": subject, "questions": request["questions"],
                     "lookup": {"status": lookup["status"], "issues": lookup["issues"]},
                     "evidence": list(seen.values())}
    if len(seen) > MAX_RECORDS or len(json.dumps(seen_by_model)) > 14_000:
        raise ValueError("Request exceeds research context budget")
    return request


def validate_records(batch: SourceBatch, hosts: frozenset[str]) -> list[SourceRecord]:
    validate_shape(batch.records, list_schema(SOURCE_SCHEMA, MAX_RECORDS), "records")
    records = deepcopy(batch.records)
    ids: set[str] = set()
    for item in records:
        rid = item["record_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", rid) or rid in ids or rid.startswith("prior_"):
            raise ValueError("Source record IDs must be unique and stable")
        ids.add(rid)
        validate_dates(dict(item))
        validate_url(item["source_locator"], hosts)
        if item["subject"]["kind"] in ("mpn", "distributor") and not item["subject"]["namespace"]:
            raise ValueError("Source identity needs a namespace")
        status = item["lifecycle_status"]
        if (item["category"] == "lifecycle") != (status is not None):
            raise ValueError("Only explicit lifecycle facts may have a lifecycle status")
        if status and status.casefold() not in item["claim"].casefold():
            raise ValueError("Lifecycle status must be present in the source claim")
    if len(json.dumps(records)) > 14_000:
        raise ValueError("Sources exceed research context budget")
    return records
