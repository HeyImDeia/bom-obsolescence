"""First approved research adapter: DigiKey ProductDetails, exact MPNs only.

No page content or model-generated URL is fetched. Python extracts allowlisted
provider fields; publication/effective dates are unknown in this adapter.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Callable

from ..contracts import PartIdentity
from .digikey import DigiKeyClient, DigiKeyError, DigiKeyNoRecord
from .evidence_records import SourceBatch, SourceRecord


DIGIKEY_SOURCE_HOSTS = frozenset({"www.digikey.com"})


class DigiKeyLifecycleSources:
    def __init__(self, client: DigiKeyClient, *, clock: Callable[[], str] | None = None) -> None:
        self.client = client
        self.clock = clock or (lambda: datetime.now(timezone.utc).isoformat())

    def __call__(self, subject: PartIdentity) -> SourceBatch:
        limits = ["This adapter searches DigiKey ProductDetails only; manufacturer notices and PCNs were not searched."]
        if subject["kind"] != "mpn":
            return SourceBatch(limitations=limits + ["This source adapter supports MPN identities only."])
        try:
            response = self.client.product_details(subject["value"])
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
        # Preserve the identity returned by the provider, including any mismatch.
        returned_subject: PartIdentity = {"kind": "mpn", "value": mpn, "namespace": namespace}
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
        return batch
