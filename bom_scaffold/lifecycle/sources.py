"""Approved research adapter: DigiKey ProductDetails plus DigiKey-listed PCNs, exact MPNs only.

No model-generated URL is fetched. Python extracts allowlisted provider fields.
Change notices are read only from DigiKey's document host (`pcn_documents.py`)
and handed to the researcher as `PcnNotice`s for the separate PCN call.
"""
from __future__ import annotations

from datetime import datetime, timezone
import re
from typing import Any, Callable

from ..contracts import PartIdentity
from ..clients.digikey import DigiKeyClient, DigiKeyDuplicateProducts, DigiKeyError, DigiKeyNoRecord
from .evidence_records import MAX_RECORDS, SourceBatch, SourceRecord
from .pcn_classifier import MAX_NOTICES, PcnNotice, eol_signal
from .manufacturers import same_manufacturer
from .service import _duplicate_manufacturer_id, _normalized, _pcn_product_number
from .pcn_documents import (
    PCN_DOCUMENT_HOST, NoticeUnreadable, PdfReaderMissing, approved_document_url, parse_notice, read_notice,
)


DIGIKEY_SOURCE_HOSTS = frozenset({"www.digikey.com", PCN_DOCUMENT_HOST})
MAX_FETCHED_NOTICES = 10
_LOGIN_CODES = {"digikey_pcn_not_configured", "digikey_pcn_login_missing", "digikey_pcn_login_expired"}
_COVERAGE = {
    "family": "The notice names the part family, not the exact MPN.",
    "none": "The requested MPN was not found in the notice's affected-device list.",
}


class DigiKeyLifecycleSources:
    def __init__(self, client: DigiKeyClient, *, clock: Callable[[], str] | None = None,
                 read_document: Callable[[str], str] = read_notice) -> None:
        self.client = client
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())
        self.read_document = read_document

    def __call__(self, subject: PartIdentity) -> SourceBatch:
        limits = ["This adapter searches DigiKey ProductDetails and DigiKey-listed change notices only."]
        if subject["kind"] != "mpn":
            return SourceBatch(limitations=limits + ["This source adapter supports MPN identities only."])
        try:
            try:
                response = self.client.product_details(subject["value"])
            except DigiKeyDuplicateProducts:
                # Same rule as lookup_lifecycle: pick the listing by manufacturer name.
                manufacturer_id, ambiguity = _duplicate_manufacturer_id(subject, self.client)
                if ambiguity:
                    return SourceBatch(limitations=limits + [_short(ambiguity)])
                response = self.client.product_details(subject["value"], manufacturer_id)
        except DigiKeyNoRecord:
            return SourceBatch(limitations=limits + ["DigiKey returned no product record."])
        except DigiKeyError:
            return SourceBatch(failure_codes=["evidence_researcher_tool_failed"], limitations=limits)
        retrieved_at = self.clock()
        product = response.get("Product")
        if not isinstance(product, dict):
            raise ValueError("Missing product")
        manufacturer = product.get("Manufacturer")
        mpn = product.get("ManufacturerProductNumber")
        namespace = manufacturer.get("Name") if isinstance(manufacturer, dict) else None
        locator = product.get("ProductUrl")
        if (not isinstance(mpn, str) or not mpn.strip()
                or not isinstance(namespace, str) or not namespace.strip()
                or not isinstance(locator, str) or not locator.strip()):
            raise ValueError("Incomplete provider identity or source locator")
        # The requested identity when DigiKey's names the same part and manufacturer
        # ("Microchip" vs "Microchip Technology"); otherwise the returned one, as a mismatch.
        returned_subject: PartIdentity = {"kind": "mpn", "value": mpn, "namespace": namespace}
        same_part = (_normalized(mpn) == _normalized(subject["value"])
                     and same_manufacturer(subject["namespace"], namespace))
        if same_part and returned_subject != subject:
            returned_subject = {"kind": "mpn", "value": subject["value"], "namespace": subject["namespace"]}
            limits.append(_short(f"DigiKey names the manufacturer {namespace!r} and the part {mpn!r}."))
        record: SourceRecord = {
            "record_id": "digikey_status", "subject": returned_subject,
            "claim": "", "source_locator": locator, "publisher": "DigiKey",
            "retrieved_at": retrieved_at, "published_on": None, "effective_on": None,
            "limitations": ["DigiKey is a distributor; its product status is not a manufacturer lifecycle declaration.",
                            "Manufacturer publication and effective dates are not provided by this record."],
            "authority": "distributor", "category": "lifecycle", "lifecycle_status": None,
        }
        batch = SourceBatch(limitations=limits)
        raw_status = product.get("ProductStatus")
        status = raw_status.get("Status") if isinstance(raw_status, dict) else raw_status
        if isinstance(status, str) and status.strip():
            batch.records.append({**record, "claim": f"DigiKey reports ProductStatus={status!r}.",
                                  "lifecycle_status": status})
        else:
            batch.limitations.append("The returned DigiKey record has no product status.")
        quantity = product.get("QuantityAvailable")
        if type(quantity) is int and quantity >= 0:
            batch.records.append({**record, "record_id": "digikey_stock", "category": "availability",
                                  "claim": f"DigiKey reports QuantityAvailable={quantity} at retrieval time.",
                                  "limitations": ["Stock changes over time and does not establish lifecycle status."]})
        self._add_notices(batch, product, returned_subject, record)
        return batch

    def _add_notices(self, batch: SourceBatch, product: dict[str, Any], subject: PartIdentity,
                     base: SourceRecord) -> None:
        """R1-R3, R7-R9: DigiKey's notice list, each PDF read on its own."""
        number = _pcn_product_number(subject, product)
        if not number:
            batch.limitations.append("PCNs were not searched: no DigiKey product number was available.")
            return
        if not self.client.can_fetch_pcns:
            batch.limitations.append("PCNs were not searched: no DigiKey user login is configured.")
            return
        try:
            response = self.client.product_change_notifications(number)
        except DigiKeyNoRecord:
            batch.limitations.append("DigiKey lists no change notices for this product.")
            return
        except DigiKeyError as exc:
            if exc.code in _LOGIN_CODES:
                batch.limitations.append("PCNs were not searched: the DigiKey user login is missing or expired.")
            else:
                batch.failure_codes.append("evidence_researcher_tool_failed")
                batch.limitations.append("DigiKey's change-notice list could not be retrieved.")
            return
        listed = response.get("ProductChangeNotifications")
        returned = response.get("DigiKeyPartNumber")
        if not isinstance(listed, list) or (isinstance(returned, str) and _normalized(returned) != _normalized(number)):
            batch.failure_codes.append("evidence_researcher_tool_failed")
            batch.limitations.append("DigiKey's change-notice list had an unexpected shape or product number.")
            return
        entries = [e for e in listed if isinstance(e, dict)]
        # Fetch order: newest DigiKey description date first (never used as a record date).
        entries.sort(key=lambda e: _description_date(e.get("PcnDescription")) or "", reverse=True)
        slots = max(0, min(MAX_NOTICES, MAX_RECORDS - len(batch.records)))
        notices: list[tuple[str, PcnNotice]] = []
        failed: list[str] = []
        omitted = [_label(e) for e in entries[MAX_FETCHED_NOTICES:]]
        manufacturer = subject["namespace"] or "Manufacturer"
        for index, entry in enumerate(entries[:MAX_FETCHED_NOTICES]):
            link = entry.get("PcnLink")
            pcn_type = entry.get("PcnType") if isinstance(entry.get("PcnType"), str) else None
            label = _label(entry)
            if not approved_document_url(link):
                reason = "no document link" if link in (None, "", "UNKNOWN") else "link is not on the approved host"
                failed.append(f"{label} ({reason})")
                notice = PcnNotice(
                    record={**base, "record_id": f"pcn_{index}", "claim": f"DigiKey lists change notice {label}.",
                            "limitations": ["DigiKey lists this notice without a readable document."],
                            "category": "unspecified", "lifecycle_status": None},
                    pcn_number=label, title=label, excerpt=None, pcn_type=pcn_type)
                if eol_signal(notice):  # Decision 20: kept as a distributor record, EOL signal.
                    notices.append(("", notice))
                continue
            try:
                text = self.read_document(link)
            except PdfReaderMissing:
                batch.limitations.append("PCN documents were not read: the PDF reader (pypdf) is not installed.")
                return
            except NoticeUnreadable as exc:
                failed.append(f"{label} ({exc.reason})")
                continue
            parsed = parse_notice(text, subject["value"])
            if not parsed.excerpt:
                failed.append(f"{label} (no extractable text)")
                continue
            notes = ["Manufacturer notice retrieved from DigiKey's document host."]
            if parsed.layout == "generic":
                notes.append("Unrecognized notice layout; the excerpt is the start of the document.")
            if parsed.coverage in _COVERAGE:
                notes.append(_COVERAGE[parsed.coverage])
            if not parsed.published_on:
                notes.append("No publication date was found in the notice.")
            if not parsed.effective_on:
                notes.append("No ship date was found in the notice.")
            pcn_number = parsed.pcn_number or label
            notices.append((parsed.published_on or "", PcnNotice(
                record={**base, "record_id": f"pcn_{index}", "claim": f"{manufacturer} change notice {pcn_number}.",
                        "source_locator": link, "publisher": manufacturer, "authority": "manufacturer",
                        "published_on": parsed.published_on, "effective_on": parsed.effective_on,
                        "limitations": notes, "category": "unspecified", "lifecycle_status": None},
                pcn_number=pcn_number, title=parsed.title or label, excerpt=parsed.excerpt, pcn_type=pcn_type,
                sentences=parsed.sentences)))
        # R3: newest first by the notice's own date, undated last.
        notices.sort(key=lambda item: item[0], reverse=True)
        batch.notices = [notice for _, notice in notices[:slots]]
        omitted = [notice.pcn_number for _, notice in notices[slots:]] + omitted
        if failed:
            batch.failure_codes.append("evidence_researcher_tool_failed")
            batch.limitations.append(_listing("Change notices not read: ", failed))
        if omitted:
            batch.limitations.append(_listing("Change notices omitted over the evidence budget: ", omitted))


def _short(text: str, limit: int = 240) -> str:
    return text if len(text) <= limit else text[:limit - 1] + "…"


def _label(entry: dict[str, Any]) -> str:
    description = entry.get("PcnDescription")
    if isinstance(description, str) and description.strip() and description.strip() != "UNKNOWN":
        return " ".join(description.split())[:80]
    return "without description"


def _description_date(description: Any) -> str | None:
    """DigiKey embeds a date in PcnDescription ("Mold Compound 24/Feb/2021"); sorting only."""
    found = re.search(r"(\d{1,2})/([A-Za-z]{3})/(\d{4})", description) if isinstance(description, str) else None
    if not found:
        return None
    try:
        return datetime.strptime(" ".join(found.groups()), "%d %b %Y").date().isoformat()
    except ValueError:
        return None


def _listing(prefix: str, names: list[str], limit: int = 240) -> str:
    """One limitation line (at most 240 characters) naming as many items as fit."""
    for shown in range(len(names), 0, -1):
        rest = len(names) - shown
        text = prefix + "; ".join(names[:shown]) + (f"; and {rest} more" if rest else "") + "."
        if len(text) <= limit:
            return text
    return f"{prefix}{len(names)} notices."[:limit]
