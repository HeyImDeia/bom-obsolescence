"""Workstream 3: normal lookups, Evidence Researcher and lifecycle interpretation."""
from __future__ import annotations

import ast
from copy import copy
from datetime import date, datetime, timezone
from functools import lru_cache
import re
from typing import Any, Callable, Literal
from urllib.parse import quote
from uuid import uuid4

from ..contracts import (
    Evidence, EvidenceResearchRequest, EvidenceResearchResult,
    Issue, LifecycleResult, Outcome, PartIdentity, PcnClassification,
)
from ..clients.digikey import (
    DigiKeyClient, DigiKeyDuplicateProducts, DigiKeyError, DigiKeyNoRecord,
)
from .evidence_records import validate_request
from .manufacturers import match_rank, same_manufacturer
from .evidence_researcher import EvidenceResearcher
from .nimble_researcher import NimbleResearcher
from .research_steps import failed


# DigiKey ProductStatus (casefolded) -> project lifecycle label. A new DigiKey
# word is a one-line change here; anything missing is reported as unrecognized.
_DIGIKEY_LABELS = {
    "active": "ACTIVE",
    "preliminary": "ACTIVE",
    "not for new designs": "NRND",
    "last time buy": "EOL",
    "obsolete": "OBSOLETE",
    "discontinued at digikey": "UNKNOWN",
}
_KNOWN_DIGIKEY_STATUSES = frozenset(_DIGIKEY_LABELS)


def _status_key(status_name: str) -> str:
    """Casefolded status; DigiKey sends both 'Digi-Key' and 'DigiKey' spellings."""
    return status_name.casefold().replace("digi-key", "digikey")
_RISK_LEVELS = {
    "ACTIVE": "Low", "NRND": "Medium", "EOL": "High", "OBSOLETE": "High",
    "UNKNOWN": "Unknown",
}
# Several warnings: the highest level wins. Unknown sits above Medium (nothing
# rules out a problem) but below High (a confirmed problem is worse news).
_RISK_RANK = {"Low": 0, "Medium": 1, "Unknown": 2, "High": 3}
_NOTICE_WORDS = {
    "end_of_life": "end of life",
    "design_or_part_change": "a design or part change",
    "unclear": "a change that could not be classified",
}
_STATUS_NOTES = {
    "preliminary": "The part is not yet in full production.",
    "discontinued at digikey": (
        "This means only DigiKey stopped selling it, not necessarily the manufacturer."
    ),
}
# Last-buy/last-ship dates outside this range are placeholders, not facts.
_EARLIEST_LIFECYCLE_DATE = date(1980, 1, 1)
_LATEST_LIFECYCLE_DATE = date(2100, 12, 31)
# Evidence field limits shared with the Evidence Researcher request validation.
_MAX_CLAIM = 800
_MAX_LOCATOR = 2048
# A bare snake_case field name the model sometimes lists as a gap.
_RAW_KEY = re.compile(r"[a-z0-9]+(?:_[a-z0-9]+)+")
# A light check (``lookup_lifecycle(..., include_notices=False)``) leaves this
# issue behind. It is the one marker the rest of W3 reads to recognise one.
_PCN_SKIPPED_CODE = "digikey_pcn_skipped"
_PCN_SKIPPED_MESSAGE = (
    "This was a light check: change notices not checked, so no manufacturer "
    "change or discontinuance announcement was looked for."
)
_PCN_SKIPPED_LIMITATION = (
    "Limitation: change notices not checked, so a manufacturer change or "
    "discontinuance announcement would not appear here."
)


_evidence_researcher_runner: EvidenceResearcher | NimbleResearcher | None = None


def configure_evidence_researcher(runner: EvidenceResearcher | NimbleResearcher | None) -> None:
    """Install the Python-controlled runtime; None clears its configuration."""
    global _evidence_researcher_runner
    _evidence_researcher_runner = runner


def lookup_lifecycle(
    subject: PartIdentity, *, include_notices: bool = True,
) -> Outcome[list[Evidence]]:
    """Look up exact DigiKey lifecycle facts and return source-backed evidence.

    The function preserves DigiKey's raw status. Mapping that evidence to the
    project's ACTIVE/NRND/EOL/UNKNOWN labels belongs in ``assess_lifecycle``.

    ``include_notices`` (default on, the full check) decides whether the
    manufacturer change notices (PCNs) are fetched. A *light check*
    (``include_notices=False``) makes no PCN request at all, so it spends none
    of the change-notice quota (50 calls per window) and needs no DigiKey user
    login. It records the ``digikey_pcn_skipped`` issue instead, which makes
    the outcome ``partial``, keeps the Evidence Researcher from running (see
    ``needs_research``) and is carried into the lifecycle result by
    ``assess_lifecycle``.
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
    return _lookup_digikey(
        subject, client, _utc_now(), include_notices=include_notices
    )


def lookup_manufacturers(subject: PartIdentity) -> Outcome[list[Evidence]]:
    """Return DigiKey's manufacturers for one exact MPN using one search call.

    This narrow lookup exists only to resolve a BOM identity whose sole missing
    fact is its manufacturer. It deliberately does not request product details
    or change notices; a confirmed identity goes through ``lookup_lifecycle``
    afterward like every other resolved part.
    """
    issue = _validate_manufacturer_lookup_subject(subject)
    if issue:
        return {"status": "failed", "value": None, "issues": [issue], "evidence": []}
    try:
        client = _default_digikey_client()
    except DigiKeyError as exc:
        return _failed_provider_outcome(subject, exc)
    return _lookup_manufacturers_digikey(subject, client, _utc_now())


@lru_cache(maxsize=1)
def _default_digikey_client() -> DigiKeyClient:
    """Reuse OAuth tokens across all part lookups in one process."""
    return DigiKeyClient.from_environment()


def digikey_client() -> DigiKeyClient:
    """The one DigiKey client this process uses.

    Exposed so a caller outside W3 -- the vendor-link path, which searches by
    product name before a lifecycle lookup exists -- shares its login and quota
    instead of authenticating a second time.
    """
    return _default_digikey_client()


def _lookup_manufacturers_digikey(
    subject: PartIdentity,
    client: DigiKeyClient,
    retrieved_at: str,
    evidence_id_factory: Callable[[], str] | None = None,
) -> Outcome[list[Evidence]]:
    """Shape one exact DigiKey keyword result for ``confirm_manufacturer``."""
    make_id = evidence_id_factory or (lambda: f"ev_{uuid4().hex}")
    try:
        response = client.keyword_search(subject["value"])
    except DigiKeyError as exc:
        return _failed_provider_outcome(subject, exc)
    if not isinstance(response, dict):
        return _failed_shape_outcome(subject, "DigiKey keyword search returned no object.")

    requested = _normalized(subject["value"])
    evidence: list[Evidence] = []
    seen: set[str] = set()
    search_url = (
        "https://www.digikey.com/en/products?keywords="
        + quote(subject["value"], safe="")
    )
    for key in ("ExactMatches", "Products"):
        products = response.get(key)
        for product in products if isinstance(products, list) else []:
            if not isinstance(product, dict):
                continue
            if _normalized(product.get("ManufacturerProductNumber")) != requested:
                continue
            manufacturer = product.get("Manufacturer")
            name = manufacturer.get("Name") if isinstance(manufacturer, dict) else None
            if not isinstance(name, str) or not name.strip():
                continue
            name = name.strip()
            dedupe_key = _normalized(name)
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            product_url = product.get("ProductUrl")
            source_locator = (
                product_url.strip()
                if isinstance(product_url, str) and product_url.strip()
                else search_url
            )
            found_subject: PartIdentity = {
                "kind": "mpn", "value": subject["value"], "namespace": name,
            }
            evidence.append({
                "evidence_id": make_id(),
                "subject": found_subject,
                "claim": (
                    f"DigiKey keyword search lists {subject['value']!r} "
                    f"under manufacturer {name!r}."
                ),
                "source_locator": source_locator,
                "publisher": "DigiKey",
                "retrieved_at": retrieved_at,
                "published_on": None,
                "effective_on": None,
                "limitations": [
                    "The manufacturer is taken from DigiKey, not from the BOM."
                ],
            })
    return {"status": "complete", "value": evidence, "issues": [], "evidence": evidence}


def _lookup_digikey(
    subject: PartIdentity,
    client: DigiKeyClient,
    retrieved_at: str,
    evidence_id_factory: Callable[[], str] | None = None,
    *,
    include_notices: bool = True,
) -> Outcome[list[Evidence]]:
    """Testable lookup core with transport and time supplied by the caller."""
    make_id = evidence_id_factory or (lambda: f"ev_{uuid4().hex}")
    issues: list[Issue] = []
    evidence: list[Evidence] = []

    try:
        try:
            response = client.product_details(subject["value"])
        except DigiKeyDuplicateProducts:
            manufacturer_id, ambiguity = _duplicate_manufacturer_id(subject, client)
            if ambiguity:
                return {
                    "status": "failed",
                    "value": None,
                    "issues": [
                        _issue(subject, "uncertainty", "digikey_product_ambiguous", ambiguity)
                    ],
                    "evidence": [],
                }
            response = client.product_details(subject["value"], manufacturer_id)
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
    if (
        status_name
        and isinstance(source_url, str)
        and source_url.strip()
        and not _fits_evidence(_status_claim(status_name, product), source_url.strip())
    ):
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_status_oversized",
                "The DigiKey status or product URL exceeds evidence size limits, so no status claim was emitted.",
            )
        )
    elif status_name and isinstance(source_url, str) and source_url.strip():
        limitations = [
            "DigiKey is a distributor; its status may differ from the manufacturer's lifecycle status."
        ]
        if _status_key(status_name) not in _KNOWN_DIGIKEY_STATUSES:
            limitations.append(
                "DigiKey returned an unrecognized status; lifecycle interpretation must remain unknown."
            )
            issues.append(
                _issue(
                    subject,
                    "uncertainty",
                    "digikey_status_unrecognized",
                    "DigiKey returned an unrecognized status; see the status evidence claim.",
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
    if not include_notices:
        # A light check: the PCN request is never sent, so the notice quota and
        # the DigiKey user login are both left alone.
        issues.append(
            _issue(subject, "operational", _PCN_SKIPPED_CODE, _PCN_SKIPPED_MESSAGE)
        )
    elif not digikey_number:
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


def _duplicate_manufacturer_id(
    subject: PartIdentity, client: DigiKeyClient,
) -> tuple[int | None, str | None]:
    """Pick the one manufacturer whose name matches the namespace, or explain why not.

    Only the closest-named matches count (see ``match_rank``), so the owner's own
    listing wins over an acquired brand. Returns (manufacturer_id, None) on a
    single match, else (None, message).
    """
    if subject["kind"] != "mpn" or not _normalized(subject["namespace"]):
        return None, (
            "DigiKey lists this part number under several manufacturers and no "
            "manufacturer namespace is available to choose one."
        )
    response = client.keyword_search(subject["value"])
    requested = _normalized(subject["value"])
    found: dict[str, set[Any]] = {}
    for key in ("ExactMatches", "Products"):
        products = response.get(key)
        for product in products if isinstance(products, list) else []:
            if not isinstance(product, dict):
                continue
            if _normalized(product.get("ManufacturerProductNumber")) != requested:
                continue
            manufacturer = product.get("Manufacturer")
            if not isinstance(manufacturer, dict):
                continue
            name = manufacturer.get("Name")
            if isinstance(name, str) and name.strip():
                found.setdefault(name.strip(), set()).add(manufacturer.get("Id"))
    ranks = {name: match_rank(subject["namespace"], name) for name in found}
    best = min((rank for rank in ranks.values() if rank is not None), default=None)
    matching_ids = {
        manufacturer_id
        for name, ids in found.items()
        if best is not None and ranks[name] == best
        for manufacturer_id in ids
    }
    if len(matching_ids) == 1:
        (manufacturer_id,) = matching_ids
        if isinstance(manufacturer_id, int) and not isinstance(manufacturer_id, bool):
            return manufacturer_id, None
    listed = ", ".join(sorted(found)[:10]) or "none returned by keyword search"
    if len(matching_ids) > 1:
        reason = "several DigiKey manufacturer IDs match the namespace"
    elif matching_ids:
        reason = "the matching manufacturer has no usable DigiKey ID"
    else:
        reason = "none matches the namespace"
    return None, (
        "DigiKey lists this part number under several manufacturers "
        f"({listed}); {reason}."
    )


def _validate_manufacturer_lookup_subject(subject: PartIdentity) -> Issue | None:
    """Keep the discovery call unavailable to already resolved or doubtful IDs."""
    if not isinstance(subject, dict):
        return _issue(
            {"kind": "other", "value": "<invalid>", "namespace": None},
            "input", "manufacturer_lookup_subject_invalid",
            "Manufacturer lookup requires a PartIdentity dictionary.",
        )
    if (
        subject.get("kind") != "mpn"
        or not isinstance(subject.get("value"), str)
        or not subject["value"].strip()
        or subject.get("namespace") is not None
    ):
        return _issue(
            subject,
            "input", "manufacturer_lookup_subject_invalid",
            "Manufacturer lookup requires one non-empty MPN with no namespace.",
        )
    return None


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
        if not same_manufacturer(subject["namespace"], returned_manufacturer):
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


_STATUS_CLAIM = re.compile(
    r"DigiKey reports ProductStatus=('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")"
)


def _status_from_claim(claim: str) -> str | None:
    """Read back the status written by ``_status_claim``; None for other claims."""
    match = _STATUS_CLAIM.match(claim)
    if not match:
        return None
    value = ast.literal_eval(match.group(1))
    return value if isinstance(value, str) else None


_LAST_BUY_CLAIM = re.compile(
    r", DateLastBuyChance=('(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\")"
)


def _last_buy_from_claim(claim: str) -> date | None:
    """Read back DateLastBuyChance written by ``_status_claim``; None if absent or unparseable."""
    status = _STATUS_CLAIM.match(claim)
    match = _LAST_BUY_CLAIM.search(claim, status.end()) if status else None
    if not match:
        return None
    value = ast.literal_eval(match.group(1))
    return _calendar_date(value) if isinstance(value, str) else None


def _calendar_date(value: str | None) -> date | None:
    """The date of an ISO 8601 date or timestamp; anything else is not guessed.

    Dates outside the plausible lifecycle range are placeholders ("0001-01-01",
    "1970-01-01", "9999-12-31"), not facts, so they are treated as missing.
    """
    match = re.match(r"(\d{4}-\d{2}-\d{2})(?:T|$)", (value or "").strip())
    if not match:
        return None
    try:
        day = date.fromisoformat(match.group(1))
    except ValueError:
        return None
    return day if _EARLIEST_LIFECYCLE_DATE <= day <= _LATEST_LIFECYCLE_DATE else None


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
    skipped: list[int] = []
    unrecognized_dates = 0
    seen_links: set[str] = set()
    for index, notification in enumerate(notifications):
        if not isinstance(notification, dict):
            skipped.append(index)
            continue
        link = notification.get("PcnLink")
        raw_date = notification.get("PcnChangeDate")
        if (
            not isinstance(link, str)
            or not link.strip()
            or len(link.strip()) > _MAX_LOCATOR
            or not isinstance(raw_date, str)
            or not raw_date.strip()
        ):
            skipped.append(index)
            continue
        normalized_link = link.strip().casefold()
        if normalized_link in seen_links:
            continue
        seen_links.add(normalized_link)
        limitations = ["The PCN release date is not necessarily the change's effective date."]
        published_on, date_limitation = _pcn_date(raw_date)
        if date_limitation:
            limitations.append(date_limitation)
        if published_on is None:
            unrecognized_dates += 1
        claim, claim_limitation = _pcn_claim(
            notification.get("PcnType"), notification.get("PcnDescription")
        )
        if claim_limitation:
            limitations.append(claim_limitation)
        evidence.append(
            {
                "evidence_id": make_id(),
                "subject": subject,
                "claim": claim,
                "source_locator": link.strip(),
                "publisher": "DigiKey",
                "retrieved_at": retrieved_at,
                "published_on": published_on,
                "effective_on": None,
                "limitations": limitations,
            }
        )
    if skipped:
        # One issue per response keeps many bad records within the Outcome budget.
        listed = ", ".join(str(index) for index in skipped[:20])
        more = f" and {len(skipped) - 20} more" if len(skipped) > 20 else ""
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_pcn_incomplete",
                f"PCN records {listed}{more} lack a usable source URL or publication date and were skipped.",
            )
        )
    if unrecognized_dates:
        issues.append(
            _issue(
                subject,
                "uncertainty",
                "digikey_pcn_date_unrecognized",
                f"{unrecognized_dates} PCN record(s) had a non-ISO date, so no publication date was recorded.",
            )
        )
    return evidence, issues


def _pcn_date(raw: str) -> tuple[str | None, str | None]:
    """Return an ISO 8601 date or timezone-aware timestamp, plus any limitation.

    Ambiguous formats such as 4/10/2025 are never guessed into a date.
    """
    value = raw.strip()
    shown = f" {value!r}" if len(value) <= 40 else ""
    try:
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            return date.fromisoformat(value).isoformat(), None
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None, f"DigiKey's PCN date{shown} is not ISO 8601, so no publication date was recorded."
    if parsed.utcoffset() is not None:
        return (value if "T" in value else parsed.isoformat()), None
    return (
        parsed.date().isoformat(),
        f"DigiKey's PCN timestamp{shown} has no timezone; only its calendar date was recorded.",
    )


def _pcn_claim(pcn_type: Any, description: Any) -> tuple[str, str | None]:
    """Build a bounded claim; an oversized description is flagged, never cut mid-text."""
    def claim(*values: Any) -> str:
        details = [v.strip() for v in values if isinstance(v, str) and v.strip()]
        text = "DigiKey published a product change notification"
        return text + (": " + " - ".join(details) if details else "") + "."

    full = claim(pcn_type, description)
    if len(full) <= _MAX_CLAIM:
        return full, None
    shorter = claim(pcn_type)
    if len(shorter) > _MAX_CLAIM:
        shorter = claim()
    return shorter, (
        "The PCN text was too long for an evidence claim and was omitted; "
        "read the full notice at the source link."
    )


def _fits_evidence(claim: str, source_locator: str) -> bool:
    return len(claim) <= _MAX_CLAIM and len(source_locator) <= _MAX_LOCATOR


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


# The one DigiKey status record that leaves nothing for the model to research: Active,
# with no end-of-life or discontinued flag and no last-buy date.
_CLEAN_ACTIVE_CLAIM = re.compile(
    r"DigiKey reports ProductStatus='(?i:active)'(?:, (?:EndOfLife|Discontinued)=False)*\."
)
_RESEARCH_QUESTIONS = (
    "What lifecycle status does DigiKey report for this exact part?",
    "Is there an explicit manufacturer lifecycle declaration?",
    "Has the manufacturer announced a change or discontinuance affecting this part?",
)


def _notices_skipped(lookup: Outcome[list[Evidence]]) -> bool:
    """True when the lookup was a light check that made no change-notice call."""
    return any(issue["code"] == _PCN_SKIPPED_CODE for issue in lookup["issues"])


def needs_research(lookup: Outcome[list[Evidence]]) -> list[str]:
    """Questions for the Evidence Researcher; empty when the lookup already answers.

    Only a fully answered lookup is skipped: complete with no issues, so the
    change notices were really checked, holding a single clean Active status
    record. Anything else (another status, no record, a failed or partial
    lookup, listed change notices, an end-of-life flag or a last-buy date)
    goes to the researcher.

    A light check (``include_notices=False``) is the one exception: its unchecked
    change notices would otherwise send every part to the researcher, which is
    the opposite of what a cheap check asked for, so it gets no questions. The
    unchecked notices stay on the record as ``digikey_pcn_skipped``.
    """
    if _notices_skipped(lookup):
        return []
    records = lookup["value"] or []
    if (
        lookup["status"] == "complete" and not lookup["issues"] and len(records) == 1
        and _CLEAN_ACTIVE_CLAIM.fullmatch(records[0]["claim"])
    ):
        return []
    return list(_RESEARCH_QUESTIONS)


def research_if_needed(
    subject: PartIdentity, lookup: Outcome[list[Evidence]],
) -> Outcome[EvidenceResearchResult]:
    """Run the Evidence Researcher only when ``needs_research`` has questions.

    A skipped part gets a ``not_attempted`` outcome that says why, ready to pass
    to ``assess_lifecycle``. A light check (``include_notices=False``) is always
    skipped, under its own code ``research_light_check``.
    """
    questions = needs_research(lookup)
    if questions:
        return invoke_evidence_researcher({
            "subject": subject, "lookup": lookup,
            "known_evidence": lookup["evidence"], "questions": questions,
        })
    code, message = (
        (
            "research_light_check",
            "This was a light check: change notices not checked, so the Evidence "
            "Researcher was not run either.",
        )
        if _notices_skipped(lookup)
        else (
            "research_not_needed",
            "DigiKey lists this exact part as Active, with no change notices, "
            "end-of-life flag or last-buy date, so the Evidence Researcher was not run.",
        )
    )
    return {
        "status": "not_attempted",
        "value": None,
        "issues": [{
            "kind": "operational",
            "code": code,
            "message": message,
            "scope": f"research_if_needed:{subject['value']}",
        }],
        "evidence": [],
    }


def invoke_evidence_researcher(
    request: EvidenceResearchRequest,
) -> Outcome[EvidenceResearchResult]:
    """Research source records without delegating evidence creation to the model."""
    try:
        validate_request(request)
    except (ValueError, TypeError, RecursionError):
        return failed("evidence_research_request_invalid")
    if _evidence_researcher_runner is None:
        return failed("evidence_researcher_not_configured")
    return _evidence_researcher_runner.invoke(request)


def assess_lifecycle(
    subject: PartIdentity, lookup: Outcome[list[Evidence]],
    research: Outcome[EvidenceResearchResult], *, today: date | None = None,
) -> Outcome[LifecycleResult]:
    """Python interprets evidence and preserves lookup/research problems.

    The label comes from the DigiKey status in the lookup (or in the research
    findings when the lookup has none); stock and other records stay in
    ``Outcome.evidence`` but are never cited. The outcome is ``complete`` only
    when both inputs are complete, or the lookup is complete and research was
    skipped on purpose (``not_attempted``); a failed or ``partial`` input makes
    it ``partial``, both failed ``failed``. Records the researcher lists
    in ``identity_mismatches`` stay in ``Outcome.evidence`` for review but are
    never used or cited, and make the outcome ``partial``.
    ``today`` (default: the current UTC date) decides whether an EOL part's
    last buy/ship date has passed.
    After a light check (``lookup_lifecycle(..., include_notices=False)``) the
    result's explanation ends with the limitation "change notices not checked".
    """
    issues = _input_issues(subject, lookup, research)
    evidence = _merge_evidence(
        lookup["evidence"],
        research["value"]["findings"] if research["value"] else [],
    )
    mismatch_issues, mismatched = _identity_mismatch_issues(subject, research, evidence)
    issues.extend(mismatch_issues)
    lookup_ok, research_ok = _worked(lookup), _worked(research)
    if lookup["status"] == "unsupported" or not (lookup_ok or research_ok):
        return {
            "status": "unsupported" if lookup["status"] == "unsupported" else "failed",
            "value": None, "issues": issues, "evidence": evidence,
        }
    # Research left out on purpose (see ``research_if_needed``) is not a gap when
    # the lookup answered completely. Any other input that is not ``complete``
    # (partial included) leaves the assessment ``partial``.
    skipped = research["status"] == "not_attempted" and lookup["status"] == "complete"
    status: Literal["complete", "partial"] = (
        "complete"
        if lookup["status"] == "complete"
        and (research["status"] == "complete" or skipped)
        and not mismatch_issues
        else "partial"
    )
    status_evidence = next(iter(_status_sources(lookup, research, mismatched)), None)
    if status_evidence is None:
        reason, explanation = _no_status_text(lookup_ok, research_ok, research["status"])
        result = _with_notices(
            _lifecycle_result(subject, "UNKNOWN", reason, explanation, []),
            reason, _notices(research, mismatched),
        )
        result = _with_dates(result, None, _notices(research, mismatched), today)
        result = _with_skipped_notices(result, lookup)
        result = _with_ai_sources(result, research, mismatched)
        return {"status": status, "value": result, "issues": issues, "evidence": evidence}

    status_name = _status_from_claim(status_evidence["claim"]) or ""
    key = _status_key(status_name)
    cited = [status_evidence["evidence_id"]]
    explanation = (
        f"DigiKey lists this part as {status_name} "
        f"(retrieved {status_evidence['retrieved_at'][:10]})."
    )
    if key in _STATUS_NOTES:
        explanation += " " + _STATUS_NOTES[key]
    explanation += _status_copy_note(status_name, status_evidence, lookup, research, mismatched)
    label = _DIGIKEY_LABELS.get(key)
    if label is None:
        label = "UNKNOWN"
        reason = f"DigiKey status {status_name!r} is not recognised."
        issues.append(
            {
                "kind": "uncertainty",
                "code": "lifecycle_status_unrecognized",
                "message": (
                    f"DigiKey returned the unrecognized status {status_name!r}; "
                    "the lifecycle label stays UNKNOWN."
                ),
                "scope": f"assess_lifecycle:{subject['value']}",
                "evidence_ids": cited,
            }
        )
    elif key == "discontinued at digikey":
        reason = "DigiKey stopped selling this part; the manufacturer may still make it."
    else:
        reason = f"DigiKey lists this part as {status_name}."
    result = _with_notices(
        _lifecycle_result(subject, label, reason, explanation, cited), reason, _notices(research, mismatched),
    )
    result = _with_dates(result, status_evidence, _notices(research, mismatched), today)
    result = _with_skipped_notices(result, lookup)
    result = _with_ai_sources(result, research, mismatched)
    return {"status": status, "value": result, "issues": issues, "evidence": evidence}


def _worked(outcome: Outcome[Any]) -> bool:
    """A partial input still answered; failed/unsupported/not_attempted did not."""
    return outcome["status"] in ("complete", "partial") and outcome["value"] is not None


def _status_sources(
    lookup: Outcome[list[Evidence]], research: Outcome[EvidenceResearchResult],
    mismatched: set[str],
) -> list[Evidence]:
    """DigiKey status records, lookup first; research answers when the lookup could not."""
    return [
        item
        for item in list(lookup["value"] or []) + (
            research["value"]["findings"] if research["value"] else []
        )
        if item["evidence_id"] not in mismatched
        and _status_from_claim(item["claim"]) is not None
    ]


def _status_copy_note(
    status_name: str, status_evidence: Evidence, lookup: Outcome[list[Evidence]],
    research: Outcome[EvidenceResearchResult], mismatched: set[str],
) -> str:
    """Name each differing status word in the researcher's copies of the lookup record."""
    lookup_ids = {item["evidence_id"] for item in lookup["value"] or []}
    if status_evidence["evidence_id"] not in lookup_ids:
        return ""
    words: dict[str, str] = {}
    for item in research["value"]["findings"] if research["value"] else []:
        word = _status_from_claim(item["claim"])
        if (
            word is not None and item["evidence_id"] not in mismatched
            and word.casefold() != status_name.casefold()
        ):
            words.setdefault(word.casefold(), word)
    return "".join(
        f" The researcher's DigiKey record showed {word}." for word in words.values()
    )


def _identity_mismatch_issues(
    subject: PartIdentity, research: Outcome[EvidenceResearchResult],
    evidence: list[Evidence],
) -> tuple[list[Issue], set[str]]:
    """One issue per researcher identity mismatch, plus the evidence IDs it covers.

    Mismatch strings end with ``Source: <locator>`` (see ``evidence_researcher``);
    any record at exactly that locator is treated as the mismatched source.
    """
    issues: list[Issue] = []
    mismatched: set[str] = set()
    for text in research["value"]["identity_mismatches"] if research["value"] else []:
        _, marker, locator = text.rpartition(" Source: ")
        ids = [
            item["evidence_id"] for item in evidence
            if marker and locator.strip()
            and item["source_locator"].strip() == locator.strip()
        ]
        mismatched.update(ids)
        issue: Issue = {
            "kind": "uncertainty",
            "code": "lifecycle_identity_mismatch",
            "message": (
                f"A source describes a different part and was left out: {text} "
                "Return it to W2 if this is an original part, or W4 if it is a "
                "candidate, to confirm the identity."
            ),
            "scope": f"assess_lifecycle:{subject['value']}",
        }
        if ids:
            issue["evidence_ids"] = ids
        issues.append(issue)
    return issues, mismatched


def _with_skipped_notices(
    result: LifecycleResult, lookup: Outcome[list[Evidence]],
) -> LifecycleResult:
    """Name the light check's unchecked change notices on the result itself."""
    if not _notices_skipped(lookup):
        return result
    return {
        **result,
        "explanation": result["explanation"] + " " + _PCN_SKIPPED_LIMITATION,
    }


def _with_ai_sources(
    result: LifecycleResult, research: Outcome[EvidenceResearchResult],
    mismatched: set[str],
) -> LifecycleResult:
    """Mark the cited records the Evidence Researcher found and the notices it classified.

    Lookup records are Python's; research findings came from searches the model
    chose, and change-notice categories are the model's (Python-checked).
    """
    findings = {
        item["evidence_id"]
        for item in (research["value"]["findings"] if research["value"] else [])
    }
    return {
        **result,
        "ai_evidence_ids": [
            evidence_id for evidence_id in result["evidence_ids"]
            if evidence_id in findings and evidence_id not in mismatched
        ],
        "pcn_classifications": [copy(notice) for notice, _ in _notices(research, mismatched)],
    }


def _no_status_text(
    lookup_ok: bool, research_ok: bool, research_status: str,
) -> tuple[str, str]:
    """Only say no source lists the part when both inputs actually looked."""
    if not lookup_ok:
        return (
            "the DigiKey lookup failed and the research found no lifecycle status.",
            "The DigiKey lookup failed, and the Evidence Researcher found no "
            "lifecycle status for this part.",
        )
    if research_status == "not_attempted":
        # Skipped on purpose (a clean Active part, or a light check); saying the
        # research failed would be untrue. The reason is already an issue.
        return (
            "DigiKey gave no lifecycle status and no research was run.",
            "DigiKey gave no lifecycle status for this part, and the Evidence "
            "Researcher was not run.",
        )
    if not research_ok:
        return (
            "DigiKey gave no lifecycle status and the research failed.",
            "DigiKey gave no lifecycle status for this part, and the Evidence "
            "Researcher failed.",
        )
    return "no source lists this part.", "No source lists a lifecycle status for this part."


def _input_issues(
    subject: PartIdentity, lookup: Outcome[list[Evidence]],
    research: Outcome[EvidenceResearchResult],
) -> list[Issue]:
    """Lookup and research issues, plus each research gap or conflict as an uncertainty."""
    issues = list(lookup["issues"]) + list(research["issues"])
    value = research["value"]
    if not value:
        return issues
    # The lookup's own messages are already issues; the model echoes them as gaps.
    echoed = {_normalized(issue["message"]).rstrip(".") for issue in lookup["issues"]}

    def own(texts: list[str]) -> list[str]:
        """Drop bare field names ("lifecycle_status") and echoed lookup messages."""
        return [
            text for text in texts
            if not _RAW_KEY.fullmatch(text.strip().rstrip("."))
            and _normalized(text).rstrip(".") not in echoed
        ]

    gaps = [
        ("research_conflict", "Source conflict", value["conflicts"]),
        ("research_unresolved_question", "Unresolved question", own(value["unresolved_questions"])),
        ("research_missing_information", "Missing information", own(value["missing_information"])),
        ("research_limitation", "Research limitation", own(value["limitations"])),
    ]
    for code, prefix, texts in gaps:
        for text in texts:
            issues.append(
                {
                    "kind": "uncertainty",
                    "code": code,
                    "message": f"{prefix}: {text}",
                    "scope": f"assess_lifecycle:{subject['value']}",
                }
            )
    return issues


def _notices(
    research: Outcome[EvidenceResearchResult], mismatched: set[str],
) -> list[tuple[PcnClassification, Evidence]]:
    """Classified change notices with their findings; a missing field means none.

    Notices whose finding describes a different part are left out.
    """
    value = research["value"]
    if not value:
        return []
    findings = {item["evidence_id"]: item for item in value["findings"]}
    return [
        (notice, findings[notice["evidence_id"]])
        for notice in value.get("pcn_classifications", [])
        if notice["evidence_id"] in findings
        and notice["evidence_id"] not in mismatched
        and notice["category"] in _NOTICE_WORDS
    ]


def _with_notices(
    result: LifecycleResult, reason: str,
    notices: list[tuple[PcnClassification, Evidence]],
) -> LifecycleResult:
    """Let change notices move the DigiKey answer; worse news wins."""
    if not notices:
        return result
    groups: dict[str, list[Evidence]] = {
        "end_of_life": [], "unquoted_end_of_life": [], "unclear": [], "design_or_part_change": [],
    }
    for notice, item in notices:
        unquoted = notice["category"] == "end_of_life" and notice["quote"] is None
        groups["unquoted_end_of_life" if unquoted else notice["category"]].append(item)
    label = result["lifecycle_label"] or "UNKNOWN"
    already_ended = label in ("EOL", "OBSOLETE")
    conflict = bool(groups["unquoted_end_of_life"]) and not groups["end_of_life"] and not already_ended
    if groups["end_of_life"] and not already_ended:
        label = "EOL"

    def dated(noun: str, items: list[Evidence], qualifier: str = "") -> str:
        dates = ", ".join(item["published_on"] or "date unknown" for item in items)
        return f"{len(items)} {noun}{'' if len(items) == 1 else 's'}{qualifier} ({dates})"

    # (level, text when most serious, text when counted after it); ties keep this order.
    digikey = reason.rstrip(".")
    warnings = [(_RISK_LEVELS[result["lifecycle_label"] or "UNKNOWN"], digikey, digikey)]
    if groups["end_of_life"]:
        text = dated("end-of-life notice", groups["end_of_life"])
        warnings.append(("High", text, text))
    if groups["unquoted_end_of_life"]:
        items = groups["unquoted_end_of_life"]
        text = dated("end-of-life notice", items, " without a verified quote")
        warnings.append(("High", text + ", " + _by_hand(items), text))
    if groups["unclear"]:
        items = groups["unclear"]
        warnings.append((
            "Medium", dated("unclear change notice", items) + ", " + _by_hand(items),
            f"{len(items)} unclear notice{'' if len(items) == 1 else 's'} to check by hand",
        ))
    if groups["design_or_part_change"]:
        text = dated("design change", groups["design_or_part_change"]) + ", check the datasheet"
        warnings.append(("Low", text, text))
    warnings.sort(key=lambda warning: -_RISK_RANK[warning[0]])
    level, first, _ = warnings[0]
    rest = [later for _, _, later in warnings[1:]]
    risk = f"{level}: {first}" + (f"; also {', '.join(rest)}" if rest else "") + "."

    explanation = result["explanation"]
    for notice, item in notices:
        date_text = f"dated {item['published_on']}" if item["published_on"] else "with no date"
        explanation += (
            f" {item['publisher'] or 'An unnamed publisher'} change notice {date_text} "
            f"reports {_NOTICE_WORDS[notice['category']]}"
        )
        explanation += f": \"{notice['quote']}\"" if notice["quote"] else "; it has no verified quote."
    if conflict:
        explanation += (
            " The end-of-life notice has no verified quote and DigiKey does not confirm it, "
            "so the lifecycle is left open until the notice is checked."
        )
    cited = list(result["evidence_ids"])
    for _, item in notices:
        if item["evidence_id"] not in cited:
            cited.append(item["evidence_id"])
    return {
        "subject": result["subject"],
        "state": "conflicting" if conflict else ("unknown" if label == "UNKNOWN" else "known"),
        "lifecycle_label": None if conflict else label,
        "risk_level": level,
        "risk_summary": risk,
        "explanation": explanation,
        "evidence_ids": cited,
    }


def _with_dates(
    result: LifecycleResult, status_evidence: Evidence | None,
    notices: list[tuple[PcnClassification, Evidence]], today: date | None,
) -> LifecycleResult:
    """Name an ended part's last buy/ship dates; a passed one makes EOL OBSOLETE.

    The last buy date is DigiKey's DateLastBuyChance, the last ship date the
    earliest ``effective_on`` of a verified end-of-life notice.
    """
    label = result["lifecycle_label"]
    if label not in ("EOL", "OBSOLETE"):
        return result
    today = today or datetime.now(timezone.utc).date()
    ship_dates = [
        day for notice, item in notices
        if notice["category"] == "end_of_life" and notice["quote"] is not None
        for day in [_calendar_date(item["effective_on"])] if day is not None
    ]
    dates = [
        ("last buy date", _last_buy_from_claim(status_evidence["claim"]) if status_evidence else None),
        ("last ship date", min(ship_dates, default=None)),
    ]
    clauses: list[str] = []
    explanation = result["explanation"]
    for noun, day in dates:
        if day is None:
            continue
        if day < today:
            label = "OBSOLETE"
            clauses.append(f"{noun} passed {day.isoformat()}")
            explanation += f" The {noun} {day.isoformat()} has passed."
        else:
            clauses.append(f"{noun} {day.isoformat()} ({_time_until(day, today)})")
    if not clauses:
        return result
    if label != result["lifecycle_label"]:
        explanation += " The part is therefore treated as obsolete."
    dated: LifecycleResult = {
        **result,
        "lifecycle_label": label,
        "risk_summary": result["risk_summary"].rstrip(".") + "; " + "; ".join(clauses) + ".",
        "explanation": explanation,
    }
    last_buy = dates[0][1]
    if last_buy is not None:
        dated["last_buy_date"] = last_buy.isoformat()
    return dated


def _time_until(day: date, today: date) -> str:
    """Whole calendar months: the same day-of-month N months on is "in N months"."""
    if day == today:
        return "today"
    months = (day.year - today.year) * 12 + day.month - today.month - (day.day < today.day)
    if months == 0:
        return "in under a month"
    return f"in {months} month{'' if months == 1 else 's'}"


def _by_hand(items: list[Evidence]) -> str:
    return "check this notice by hand" if len(items) == 1 else "check these notices by hand"


def _lifecycle_result(
    subject: PartIdentity, label: str, reason: str, explanation: str,
    evidence_ids: list[str],
) -> LifecycleResult:
    return {
        "subject": subject,
        "state": "unknown" if label == "UNKNOWN" else "known",
        "lifecycle_label": label,
        "risk_level": _RISK_LEVELS[label],
        "risk_summary": f"{_RISK_LEVELS[label]}: {reason}",
        "explanation": explanation,
        "evidence_ids": evidence_ids,
    }


def _merge_evidence(*groups: list[Evidence]) -> list[Evidence]:
    """Keep every record once, in arrival order."""
    seen: set[str] = set()
    merged: list[Evidence] = []
    for group in groups:
        for item in group:
            if item["evidence_id"] not in seen:
                seen.add(item["evidence_id"])
                merged.append(item)
    return merged
