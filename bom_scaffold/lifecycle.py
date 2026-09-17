"""Workstream 3: normal lookups, Evidence Researcher and lifecycle interpretation."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
from typing import Any, Callable, Literal
from uuid import uuid4

from .contracts import (
    Evidence, EvidenceResearchRequest, EvidenceResearchResult,
    Issue, LifecycleResult, Outcome, PartIdentity,
)
from .digikey import DigiKeyClient, DigiKeyError, DigiKeyNoRecord


_KNOWN_DIGIKEY_STATUSES = {
    "active",
    "obsolete",
    "discontinued at digi-key",
    "last time buy",
    "not for new designs",
    "preliminary",
}


def lookup_lifecycle(subject: PartIdentity) -> Outcome[list[Evidence]]:
    """Look up exact DigiKey lifecycle facts and return source-backed evidence.

    The function preserves DigiKey's raw status. Mapping that evidence to the
    project's ACTIVE/NRND/EOL/UNKNOWN labels belongs in ``assess_lifecycle``.
    """
    issue = _validate_subject(subject)
    if issue:
        status: Literal["unsupported", "failed"] = (
            "unsupported" if issue["kind"] == "unsupported" else "failed"
        )
        return {"status": status, "value": None, "issues": [issue], "evidence": []}

    try:
        client = _default_digikey_client()
    except DigiKeyError as exc:
        return _failed_provider_outcome(subject, exc)
    return _lookup_digikey(subject, client, _utc_now())


@lru_cache(maxsize=1)
def _default_digikey_client() -> DigiKeyClient:
    """Reuse OAuth tokens across all part lookups in one process."""
    return DigiKeyClient.from_environment()


def _lookup_digikey(
    subject: PartIdentity,
    client: DigiKeyClient,
    retrieved_at: str,
    evidence_id_factory: Callable[[], str] | None = None,
) -> Outcome[list[Evidence]]:
    """Testable lookup core with transport and time supplied by the caller."""
    make_id = evidence_id_factory or (lambda: f"ev_{uuid4().hex}")
    issues: list[Issue] = []
    evidence: list[Evidence] = []

    try:
        response = client.product_details(subject["value"])
    except DigiKeyNoRecord:
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_no_record",
                "DigiKey has no matching product record; lifecycle research is required.",
            )
        )
        return {"status": "complete", "value": [], "issues": issues, "evidence": []}
    except DigiKeyError as exc:
        return _failed_provider_outcome(subject, exc)

    product = response.get("Product")
    if not isinstance(product, dict):
        return _failed_shape_outcome(subject, "DigiKey response has no Product object.")
    mismatch = _identity_mismatch(subject, product)
    if mismatch:
        return {
            "status": "failed",
            "value": None,
            "issues": [
                _issue(subject, "uncertainty", "digikey_identity_mismatch", mismatch)
            ],
            "evidence": [],
        }

    status_name = _status_name(product.get("ProductStatus"))
    source_url = product.get("ProductUrl")
    if not status_name:
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_status_missing",
                "The exact DigiKey product record contains no lifecycle status.",
            )
        )
    if not isinstance(source_url, str) or not source_url.strip():
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_source_missing",
                "The DigiKey result has no inspectable product URL, so no status claim was emitted.",
            )
        )
    if status_name and isinstance(source_url, str) and source_url.strip():
        limitations = [
            "DigiKey is a distributor; its status may differ from the manufacturer's lifecycle status."
        ]
        if status_name.casefold() not in _KNOWN_DIGIKEY_STATUSES:
            limitations.append(
                "DigiKey returned an unrecognized status; lifecycle interpretation must remain unknown."
            )
            issues.append(
                _issue(
                    subject,
                    "uncertainty",
                    "digikey_status_unrecognized",
                    f"DigiKey returned the unrecognized status {status_name!r}.",
                )
            )
        evidence.append(
            {
                "evidence_id": make_id(),
                "subject": subject,
                "claim": _status_claim(status_name, product),
                "source_locator": source_url.strip(),
                "publisher": "DigiKey",
                "retrieved_at": retrieved_at,
                "published_on": None,
                "effective_on": None,
                "limitations": limitations,
            }
        )

    digikey_number = _pcn_product_number(subject, product)
    if not digikey_number:
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_pcn_product_number_missing",
                "No exact DigiKey product number was available for PCN lookup.",
            )
        )
    elif not client.can_fetch_pcns:
        issues.append(
            _issue(
                subject,
                "operational",
                "digikey_pcn_not_configured",
                "PCN lookup was not attempted because no three-legged DigiKey token is configured.",
            )
        )
    else:
        try:
            pcn_response = client.product_change_notifications(digikey_number)
        except DigiKeyNoRecord:
            pass
        except DigiKeyError as exc:
            issues.append(_provider_issue(subject, exc))
        else:
            pcn_evidence, pcn_issues = _parse_pcns(
                subject, digikey_number, pcn_response, retrieved_at, make_id
            )
            evidence.extend(pcn_evidence)
            issues.extend(pcn_issues)

    status: Literal["complete", "partial"] = "complete" if not issues else "partial"
    return {"status": status, "value": evidence, "issues": issues, "evidence": evidence}


def _validate_subject(subject: PartIdentity) -> Issue | None:
    if not isinstance(subject, dict):
        return _issue(
            {"kind": "other", "value": "<invalid>", "namespace": None},
            "input",
            "lifecycle_subject_invalid",
            "Lifecycle lookup requires a PartIdentity dictionary.",
        )
    kind = subject.get("kind")
    value = subject.get("value")
    namespace = subject.get("namespace")
    if kind not in {"mpn", "distributor", "other"}:
        return _issue(
            subject, "input", "lifecycle_subject_invalid", "Part identity kind is invalid."
        )
    if not isinstance(value, str) or not value.strip():
        return _issue(
            subject,
            "input",
            "lifecycle_subject_invalid",
            "Part identity value must be a non-empty string.",
        )
    if namespace is not None and not isinstance(namespace, str):
        return _issue(
            subject,
            "input",
            "lifecycle_subject_invalid",
            "Part identity namespace must be a string or None.",
        )
    if kind == "other":
        return _issue(
            subject,
            "unsupported",
            "lifecycle_identity_unsupported",
            "DigiKey lifecycle lookup does not support identity kind 'other'.",
        )
    if kind == "mpn" and (not isinstance(namespace, str) or not namespace.strip()):
        return _issue(
            subject,
            "input",
            "lifecycle_manufacturer_required",
            "An MPN requires its manufacturer namespace for exact matching.",
        )
    if kind == "distributor" and _normalized(namespace) not in {"digikey", "digi-key"}:
        return _issue(
            subject,
            "unsupported",
            "lifecycle_distributor_unsupported",
            "Only DigiKey distributor part numbers are supported by this lookup.",
        )
    return None


def _identity_mismatch(subject: PartIdentity, product: dict[str, Any]) -> str | None:
    if subject["kind"] == "mpn":
        returned_mpn = product.get("ManufacturerProductNumber")
        manufacturer = product.get("Manufacturer")
        returned_manufacturer = (
            manufacturer.get("Name") if isinstance(manufacturer, dict) else None
        )
        if _normalized(returned_mpn) != _normalized(subject["value"]):
            return "DigiKey returned a different manufacturer part number."
        if _normalized(returned_manufacturer) != _normalized(subject["namespace"]):
            return "DigiKey returned a different manufacturer namespace."
        return None

    requested = _normalized(subject["value"])
    if requested not in {_normalized(number) for number in _variation_numbers(product)}:
        return "DigiKey returned a product that does not contain the requested DigiKey part number."
    return None


def _status_name(raw_status: Any) -> str | None:
    if isinstance(raw_status, str):
        return raw_status.strip() or None
    if isinstance(raw_status, dict):
        value = raw_status.get("Status")
        if isinstance(value, str):
            return value.strip() or None
    return None


def _status_claim(status_name: str, product: dict[str, Any]) -> str:
    facts = [f"ProductStatus={status_name!r}"]
    for field in ("EndOfLife", "Discontinued", "DateLastBuyChance"):
        value = product.get(field)
        if value is not None:
            facts.append(f"{field}={value!r}")
    return "DigiKey reports " + ", ".join(facts) + "."


def _variation_numbers(product: dict[str, Any]) -> list[str]:
    variations = product.get("ProductVariations")
    if not isinstance(variations, list):
        return []
    numbers: list[str] = []
    for variation in variations:
        if not isinstance(variation, dict):
            continue
        number = variation.get("DigiKeyProductNumber")
        if isinstance(number, str) and number.strip():
            numbers.append(number.strip())
    return numbers


def _pcn_product_number(
    subject: PartIdentity,
    product: dict[str, Any],
) -> str | None:
    numbers = _variation_numbers(product)
    if subject["kind"] == "distributor":
        requested = _normalized(subject["value"])
        return next((number for number in numbers if _normalized(number) == requested), None)
    return numbers[0] if numbers else None


def _parse_pcns(
    subject: PartIdentity,
    requested_number: str,
    response: dict[str, Any],
    retrieved_at: str,
    make_id: Callable[[], str],
) -> tuple[list[Evidence], list[Issue]]:
    response_number = response.get("DigiKeyPartNumber")
    if (
        isinstance(response_number, str)
        and _normalized(response_number) != _normalized(requested_number)
    ):
        return [], [
            _issue(
                subject,
                "uncertainty",
                "digikey_pcn_identity_mismatch",
                "DigiKey returned PCNs for a different product number.",
            )
        ]
    notifications = response.get("ProductChangeNotifications")
    if not isinstance(notifications, list):
        return [], [
            _issue(
                subject,
                "operational",
                "digikey_response_invalid",
                "DigiKey returned an invalid PCN response shape.",
            )
        ]

    evidence: list[Evidence] = []
    issues: list[Issue] = []
    seen_links: set[str] = set()
    for index, notification in enumerate(notifications):
        if not isinstance(notification, dict):
            issues.append(_malformed_pcn_issue(subject, index))
            continue
        link = notification.get("PcnLink")
        published_on = notification.get("PcnChangeDate")
        if (
            not isinstance(link, str)
            or not link.strip()
            or not isinstance(published_on, str)
            or not published_on.strip()
        ):
            issues.append(_malformed_pcn_issue(subject, index))
            continue
        normalized_link = link.strip().casefold()
        if normalized_link in seen_links:
            continue
        seen_links.add(normalized_link)
        pcn_type = notification.get("PcnType")
        description = notification.get("PcnDescription")
        details = [
            value.strip()
            for value in (pcn_type, description)
            if isinstance(value, str) and value.strip()
        ]
        claim = "DigiKey published a product change notification"
        if details:
            claim += ": " + " - ".join(details)
        claim += "."
        evidence.append(
            {
                "evidence_id": make_id(),
                "subject": subject,
                "claim": claim,
                "source_locator": link.strip(),
                "publisher": "DigiKey",
                "retrieved_at": retrieved_at,
                "published_on": published_on.strip(),
                "effective_on": None,
                "limitations": [
                    "The PCN release date is not necessarily the change's effective date."
                ],
            }
        )
    return evidence, issues


def _malformed_pcn_issue(subject: PartIdentity, index: int) -> Issue:
    return _issue(
        subject,
        "uncertainty",
        "digikey_pcn_incomplete",
        f"PCN record {index} lacks a source URL or publication date and was skipped.",
    )


def _normalized(value: Any) -> str:
    return value.strip().casefold() if isinstance(value, str) else ""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _issue(
    subject: PartIdentity,
    kind: Literal["input", "uncertainty", "unsupported", "operational"],
    code: str,
    message: str,
) -> Issue:
    value = subject.get("value", "<unknown>") if isinstance(subject, dict) else "<unknown>"
    return {
        "kind": kind,
        "code": code,
        "message": message,
        "scope": f"lookup_lifecycle:{value}",
    }


def _provider_issue(subject: PartIdentity, error: DigiKeyError) -> Issue:
    return _issue(subject, "operational", error.code, str(error))


def _failed_provider_outcome(
    subject: PartIdentity, error: DigiKeyError,
) -> Outcome[list[Evidence]]:
    return {
        "status": "failed",
        "value": None,
        "issues": [_provider_issue(subject, error)],
        "evidence": [],
    }


def _failed_shape_outcome(
    subject: PartIdentity, message: str,
) -> Outcome[list[Evidence]]:
    return {
        "status": "failed",
        "value": None,
        "issues": [
            _issue(subject, "operational", "digikey_response_invalid", message)
        ],
        "evidence": [],
    }


def invoke_evidence_researcher(request: EvidenceResearchRequest) -> Outcome[EvidenceResearchResult]:
    """Boundary for the Evidence Researcher role; no prompt, model or tool is provided."""
    raise NotImplementedError("The team will implement the Evidence Researcher")


def assess_lifecycle(
    subject: PartIdentity, lookup: Outcome[list[Evidence]],
    research: Outcome[EvidenceResearchResult],
) -> Outcome[LifecycleResult]:
    """Python interprets evidence and preserves lookup/research problems."""
    raise NotImplementedError("The team will implement lifecycle assessment")
