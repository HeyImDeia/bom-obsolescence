"""Record DigiKey's answers and notice texts as fixtures, and replay them offline.

Benchmark and test support; nothing in production imports this module.

Recording wraps the two injection points of `DigiKeyLifecycleSources` (the client
and the document reader), so the real adapter decides what is asked. Replay stands
in for both: the real lookup, adapter and notice parser then run on saved data and
make no DigiKey call.

One folder holds the set (tests/data/lifecycle/pcn):

- `<part>_digikey.json`  DigiKey's answers for one part, in call order. The product
                         answer keeps only the fields the lookup and the adapter read.
- `<part>_pcns.json`     DigiKey's change-notice list for the part.
- `<document>.txt`       the extracted text of one notice, named after its link.
- `documents.json`       document address -> {"file": ...} or {"unreadable": reason}.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from hashlib import sha1
import json
from pathlib import Path
import re
from typing import Any, Callable, Mapping, Sequence, cast
from urllib.parse import unquote, urlsplit

from ..clients.digikey import DigiKeyClient, DigiKeyDuplicateProducts, DigiKeyError, DigiKeyNoRecord
from ..contracts import PartIdentity
from .pcn_classifier import _EOL_WORDS
from .pcn_documents import (
    NoticeUnreadable, PdfReaderMissing, approved_document_url, mpn_coverage, parse_notice, read_notice,
)
from .sources import DigiKeyLifecycleSources


DOCUMENT_INDEX = "documents.json"
# Errors that are DigiKey's answer about the part. They are saved; any other error is a failed call.
_ANSWER_ERRORS: dict[str, type[DigiKeyError]] = {
    "DigiKeyNoRecord": DigiKeyNoRecord, "DigiKeyDuplicateProducts": DigiKeyDuplicateProducts,
}
# What is saved of each DigiKey answer: the fields `_lookup_digikey`, `_duplicate_manufacturer_id`
# and the source adapter read, and for the change-notice list the form of the existing fixtures.
# Everything else (prices, account and locale data) is dropped before anything is written.
_SEARCH_HIT = [{"ManufacturerProductNumber": True, "Manufacturer": {"Id": True, "Name": True}}]
_SAVED_FIELDS: dict[str, dict[str, Any]] = {
    "product_details": {"Product": {
        "ManufacturerProductNumber": True, "Manufacturer": {"Name": True}, "ProductStatus": {"Status": True},
        "ProductUrl": True, "EndOfLife": True, "Discontinued": True, "DateLastBuyChance": True,
        "QuantityAvailable": True, "ProductVariations": [{"DigiKeyProductNumber": True}]}},
    "keyword_search": {"ExactMatches": _SEARCH_HIT, "Products": _SEARCH_HIT},
    "product_change_notifications": {"DigiKeyPartNumber": True, "ProductChangeNotifications": [{
        "DigiKeyPartNumber": True, "PcnChangeDate": True, "PcnTypeId": True, "PcnType": True,
        "PcnDescription": True, "PcnLink": True}]},
}


def _kept(value: Any, fields: Any) -> Any:
    """`value` cut down to `fields`; a scalar where an object was expected is kept as DigiKey sent it."""
    if fields is True or value is None or isinstance(value, (str, int, float)):
        return value
    if isinstance(fields, list):
        return [_kept(item, fields[0]) for item in value] if isinstance(value, list) else None
    if isinstance(value, dict):
        return {key: _kept(value[key], inner) for key, inner in fields.items() if key in value}
    return None


class NotRecorded(LookupError):
    """Replay was asked for something the recording does not hold."""


@dataclass(frozen=True)
class ListedNotice:
    """One entry of a part's change-notice list. A notice shared by parts has one row per part."""
    part: str
    manufacturer: str       # DigiKey's name for the part's manufacturer; the requested one without a product
    description: Any
    pcn_type: Any
    link: Any
    file: str | None        # the notice's text file, when it was read
    unreadable: str | None  # why there is no text


@dataclass(frozen=True)
class RecordedNotice:
    """One notice of the set: one document address, with every part that lists it."""
    address: str
    file: str | None
    unreadable: str | None
    layout: str | None                   # the parser's layout of the text
    listings: tuple[ListedNotice, ...]
    coverage: dict[str, str]             # part -> exact / family / none: does the text name the part

    @property
    def manufacturers(self) -> tuple[str, ...]:
        return tuple(sorted({listing.manufacturer for listing in self.listings}))


class NoticeFixtures:
    """The recorded set in one folder."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)

    # ---------------------------------------------------------------- replay

    def replay_client(self) -> DigiKeyClient:
        """Stands in for the DigiKey client, for every recorded part."""
        return ReplayClient([call for part in self._parts() for call in part["calls"]])

    def read_document(self, address: str) -> str:
        """Stands in for the adapter's document reader."""
        entry = self.documents().get(address)
        if entry is None:
            raise NotRecorded(f"No recorded notice for {address!r}.")
        if "unreadable" in entry:
            raise NoticeUnreadable(entry["unreadable"])
        # Universal newlines, like every reader of the existing notice fixtures.
        return (self.folder / entry["file"]).read_text(encoding="utf-8")

    def subjects(self) -> list[PartIdentity]:
        """The recorded parts."""
        return [part["subject"] for part in self._parts()]

    def documents(self) -> dict[str, dict[str, str]]:
        """Document address -> {"file": name} or {"unreadable": reason}."""
        path = self.folder / DOCUMENT_INDEX
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}

    def listed_notices(self) -> list[ListedNotice]:
        """Every notice DigiKey lists for every recorded part: its text file, or why there is none."""
        documents = self.documents()
        notices = []
        for part in self._parts():
            for entry in _listed(part):
                link = entry.get("PcnLink")
                document = documents.get(link, {}) if isinstance(link, str) else {}
                reason = document.get("unreadable")
                if not approved_document_url(link):  # The adapter's two reasons for not fetching.
                    reason = "no document link" if link in (None, "", "UNKNOWN") else "link is not on the approved host"
                elif not document:
                    reason = "not recorded"
                notices.append(ListedNotice(
                    part=part["subject"]["value"], manufacturer=_part_facts(part)[0],
                    description=entry.get("PcnDescription"), pcn_type=entry.get("PcnType"), link=link,
                    file=document.get("file"), unreadable=reason))
        return notices

    def recorded_notices(self) -> list[RecordedNotice]:
        """The notice-level set: every document address once, with its parts, layout and coverage.

        List entries without a link on the approved host have no document and are not here
        (see `listed_notices`). The text is parsed by Python only; no model is involved.
        """
        by_address: dict[str, list[ListedNotice]] = {}
        for listing in self.listed_notices():
            if approved_document_url(listing.link):
                by_address.setdefault(listing.link, []).append(listing)
        notices = []
        for address, listings in by_address.items():
            first = listings[0]
            text = self.read_document(address) if first.file else None
            notices.append(RecordedNotice(
                address=address, file=first.file, unreadable=first.unreadable,
                layout=parse_notice(text, first.part).layout if text is not None else None,
                listings=tuple(listings),
                coverage={listing.part: mpn_coverage(text, listing.part) for listing in listings}
                if text is not None else {}))
        return notices

    # ------------------------------------------------------------- recording

    def has_part(self, subject: PartIdentity) -> bool:
        return self._part_file(subject).exists()

    def listed_addresses(self, subject: PartIdentity) -> list[str]:
        """The approved-host links of a recorded part's change-notice list, in DigiKey's order."""
        links = [entry.get("PcnLink") for entry in _listed(self._load_part(self._part_file(subject)))]
        return [link for link in links if approved_document_url(link)]

    def save_part(self, subject: PartIdentity, calls: list[dict[str, Any]], recorded_at: str) -> None:
        path = self._part_file(subject)
        saved = []
        name: str | None = path.name.replace("_digikey.json", "_pcns.json")
        for call in calls:
            # One list file per part: a further change-notice answer stays in the part file.
            if name and call["call"] == "product_change_notifications" and "answer" in call:
                self._write_json(name, call["answer"])
                call = {"call": call["call"], "args": call["args"], "answer_file": name}
                name = None
            saved.append(call)
        self._write_json(path.name, {"subject": subject, "recorded_at": recorded_at, "calls": saved})

    def save_document(self, address: str, *, text: str | None = None, unreadable: str | None = None) -> None:
        index = self.documents()
        if text is None:
            index[address] = {"unreadable": unreadable or "unreadable"}
        else:
            name = self._document_name(address, index)
            self.folder.mkdir(parents=True, exist_ok=True)
            with open(self.folder / name, "w", encoding="utf-8", errors="replace", newline="\n") as handle:
                handle.write(text)
            index[address] = {"file": name}
        self._write_json(DOCUMENT_INDEX, index)

    def forget_unreadable(self) -> None:
        """Drop the unreadable entries, so that the next recording run fetches them again."""
        self._write_json(DOCUMENT_INDEX, {a: e for a, e in self.documents().items() if "file" in e})

    # -------------------------------------------------------------- internals

    def _parts(self) -> list[dict[str, Any]]:
        return [self._load_part(path) for path in sorted(self.folder.glob("*_digikey.json"))]

    def _load_part(self, path: Path) -> dict[str, Any]:
        """A part file with its change-notice list loaded in place of the file name."""
        part = cast(dict[str, Any], json.loads(path.read_text(encoding="utf-8")))
        for call in part["calls"]:
            if "answer_file" in call:
                call["answer"] = json.loads((self.folder / call.pop("answer_file")).read_text(encoding="utf-8"))
        return part

    def _part_file(self, subject: PartIdentity) -> Path:
        """`<part>_digikey.json`; the manufacturer joins the name only when two parts share a number."""
        path = self.folder / f"{_safe(subject['value'])}_digikey.json"
        if path.exists() and json.loads(path.read_text(encoding="utf-8"))["subject"] != subject:
            path = self.folder / f"{_safe(subject['value'])}~{_safe(subject['namespace'] or '')}_digikey.json"
        return path

    def _document_name(self, address: str, index: dict[str, dict[str, str]]) -> str:
        """The link's file name, as the existing fixtures; two addresses never share a file."""
        stem = _safe(re.sub(r"(?i)\.pdf$", "", unquote(urlsplit(address).path.rsplit("/", 1)[-1]))) or "notice"
        taken = {entry["file"].casefold() for other, entry in index.items() if other != address and "file" in entry}
        if f"{stem}.txt".casefold() in taken:
            stem += "~" + sha1(address.encode("utf-8")).hexdigest()[:8]
        return f"{stem}.txt"

    def _write_json(self, name: str, value: Any) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.folder / name, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(value, indent=2, ensure_ascii=False, sort_keys=name == DOCUMENT_INDEX) + "\n")


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9.+-]", "_", name)[:120]


def _part_facts(part: dict[str, Any]) -> tuple[str, str]:
    """A loaded part's manufacturer and status as DigiKey gave them."""
    products = [call["answer"].get("Product") for call in part["calls"]
                if call["call"] == "product_details" and isinstance(call.get("answer"), dict)]
    product = products[-1] if products and isinstance(products[-1], dict) else {}
    maker = product.get("Manufacturer")
    name = maker.get("Name") if isinstance(maker, dict) else None
    raw = product.get("ProductStatus")
    status = raw.get("Status") if isinstance(raw, dict) else raw
    return (name if isinstance(name, str) and name.strip() else part["subject"]["namespace"] or "unknown",
            status if isinstance(status, str) and status.strip() else
            "no status" if product else "no DigiKey product record")


def summarize(fixtures: NoticeFixtures) -> dict[str, Any]:
    """Counts over the recorded set: parts, list entries, and notices once per document address."""
    loaded = fixtures._parts()
    parts = [_part_facts(part) for part in loaded]
    listed = fixtures.listed_notices()
    notices = fixtures.recorded_notices()
    # DigiKey's own label, by the end-of-life guard's word list; the text is not consulted.
    end_of_life = [notice for notice in notices
                   if any(isinstance(listing.pcn_type, str) and _EOL_WORDS.search(listing.pcn_type)
                          for listing in notice.listings)]
    layouts: dict[str, dict[str, int]] = {}
    for notice in notices:
        for maker in notice.manufacturers if notice.layout else ():
            layouts.setdefault(maker, {})[notice.layout or ""] = layouts.get(maker, {}).get(notice.layout or "", 0) + 1

    def count(values: Any) -> dict[str, int]:
        counted: dict[str, int] = {}
        for value in values:
            counted[str(value)] = counted.get(str(value), 0) + 1
        return dict(sorted(counted.items()))

    with_document = sum(len(notice.listings) for notice in notices)
    return {
        "parts": len(parts),
        "parts_by_manufacturer": count(maker for maker, _ in parts),
        "parts_by_status": count(status for _, status in parts),
        "list_entries": len(listed),
        "notices": len(notices),
        "duplicates_removed": with_document - len(notices),
        "texts": sum(notice.file is not None for notice in notices),
        "unreadable_by_reason": count(notice.unreadable for notice in notices if notice.unreadable),
        "entries_without_document": count(
            entry.unreadable for entry in listed if not approved_document_url(entry.link)),
        # A notice listed by parts of two manufacturers counts for both.
        "notices_by_manufacturer": count(maker for notice in notices for maker in notice.manufacturers),
        "texts_by_layout": count(notice.layout for notice in notices if notice.layout),
        "texts_by_manufacturer_and_layout": {maker: dict(sorted(layouts[maker].items())) for maker in sorted(layouts)},
        "notices_by_pcn_type": count(notice.listings[0].pcn_type for notice in notices),
        "end_of_life_by_pcn_type": {"notices": len(end_of_life),
                                    "texts": sum(notice.file is not None for notice in end_of_life)},
        "per_part": [{
            "part": part["subject"]["value"], "manufacturer": maker, "status": status,
            "list_entries": sum(entry.part == part["subject"]["value"] for entry in listed),
            "texts": sum(entry.part == part["subject"]["value"] and entry.file is not None for entry in listed),
        } for part, (maker, status) in zip(loaded, parts)],
    }


def _listed(part: dict[str, Any]) -> list[dict[str, Any]]:
    """The entries of a loaded part's change-notice list."""
    entries: list[dict[str, Any]] = []
    for call in part["calls"]:
        answer = call.get("answer") if call["call"] == "product_change_notifications" else None
        listed = answer.get("ProductChangeNotifications") if isinstance(answer, dict) else None
        entries += [entry for entry in listed if isinstance(entry, dict)] if isinstance(listed, list) else []
    return entries


# -------------------------------------------------------------------- replay

class ReplayClient(DigiKeyClient):
    """Stands in for the DigiKey client: recorded answers only, never a request."""

    def __init__(self, calls: Sequence[dict[str, Any]]) -> None:
        super().__init__(client_id="replay", client_secret="replay", account_id=None,
                         three_legged_access_token=None, sandbox=False, site="US", language="en",
                         currency="USD", timeout_seconds=1.0)
        self._recorded = {_call_key(call["call"], call["args"]): call for call in calls}

    @property
    def can_fetch_pcns(self) -> bool:
        return True  # A part is only recorded with the DigiKey user login.

    def product_details(self, product_number: str, manufacturer_id: int | None = None) -> dict[str, Any]:
        return self._answer("product_details", [product_number, manufacturer_id])

    def keyword_search(self, keywords: str, **_: Any) -> dict[str, Any]:
        return self._answer("keyword_search", [keywords])

    def product_change_notifications(self, digikey_product_number: str) -> dict[str, Any]:
        return self._answer("product_change_notifications", [digikey_product_number])

    def _answer(self, name: str, args: list[Any]) -> dict[str, Any]:
        call = self._recorded.get(_call_key(name, args))
        if call is None:
            raise NotRecorded(f"No recorded DigiKey answer for {name}{tuple(args)!r}.")
        if "error" in call:
            error = call["error"]
            raise _ANSWER_ERRORS.get(error["type"], DigiKeyError)(error["code"], error["message"])
        return cast(dict[str, Any], json.loads(json.dumps(call["answer"])))

    def _request_json(self, url: str, **_: Any) -> dict[str, Any]:
        raise NotRecorded("Replay makes no DigiKey request.")


def _call_key(name: str, args: list[Any]) -> str:
    return json.dumps([name, args])


# ----------------------------------------------------------------- recording

class _RecordingClient:
    """Passes the adapter's calls to the real client and keeps each answer or error."""

    def __init__(self, inner: Any) -> None:
        self.inner = inner
        self.calls: list[dict[str, Any]] = []

    @property
    def can_fetch_pcns(self) -> bool:
        return bool(self.inner.can_fetch_pcns)

    def product_details(self, product_number: str, manufacturer_id: int | None = None) -> dict[str, Any]:
        args = (product_number,) if manufacturer_id is None else (product_number, manufacturer_id)
        return self._call("product_details", [product_number, manufacturer_id],
                          lambda: self.inner.product_details(*args))

    def keyword_search(self, keywords: str) -> dict[str, Any]:
        return self._call("keyword_search", [keywords], lambda: self.inner.keyword_search(keywords))

    def product_change_notifications(self, digikey_product_number: str) -> dict[str, Any]:
        return self._call("product_change_notifications", [digikey_product_number],
                          lambda: self.inner.product_change_notifications(digikey_product_number))

    def _call(self, name: str, args: list[Any], run: Callable[[], Any]) -> dict[str, Any]:
        try:
            answer = run()
        except DigiKeyError as exc:
            self.calls.append({"call": name, "args": args, "error": {
                "type": type(exc).__name__, "code": exc.code, "message": str(exc)}})
            raise
        answer = _kept(answer, _SAVED_FIELDS[name])
        self.calls.append({"call": name, "args": args, "answer": answer})
        return cast(dict[str, Any], answer)  # The adapter sees what replay will give it.


RESERVE = 5
# A failure of one part: it is not saved and the next run asks again. Any other error ends the run.
_PART_FAILURES = {"digikey_unavailable", "digikey_connection_failed", "digikey_request_failed",
                  "digikey_response_invalid"}
_RATE_HEADER = re.compile(r"(?i)rate|burst|limit|quota|retry")
_CALL_KINDS = (("/changenotifications/", "change_notices"), ("/productdetails", "product_details"),
               ("/search/keyword", "keyword_search"), ("/oauth2/token", "token"))


class DigiKeyQuota:
    """What DigiKey's responses said about its limits, read from the client's `response_observer`."""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}                # HTTP responses by kind of call
        self.headers: dict[str, dict[str, str]] = {}   # the last rate-limit headers by kind, as sent
        self.header_names: dict[str, list[str]] = {}   # every header name of that answer, without values
        self.remaining: int | None = None              # change-notice calls left in the window

    def observe(self, url: str, headers: Mapping[str, str]) -> None:
        path = urlsplit(url).path.casefold()
        kind = next((name for marker, name in _CALL_KINDS if marker in path), "other")
        self.calls[kind] = self.calls.get(kind, 0) + 1
        self.headers[kind] = {name: value for name, value in headers.items() if _RATE_HEADER.search(name)}
        self.header_names[kind] = sorted(headers)
        if kind == "change_notices":
            left = next((value for name, value in headers.items() if name.casefold() == "x-ratelimit-remaining"), "")
            self.remaining = int(left) if left.strip().isdigit() else None


@dataclass
class RecordingRun:
    already: list[str] = field(default_factory=list)      # recorded by an earlier run, not asked again
    recorded: list[str] = field(default_factory=list)
    failed: dict[str, str] = field(default_factory=dict)  # part -> DigiKey error code, nothing saved
    left: list[str] = field(default_factory=list)         # not asked in this run
    stopped: str | None = None
    quota: DigiKeyQuota = field(default_factory=DigiKeyQuota)


def record_parts(fixtures: NoticeFixtures, subjects: Sequence[PartIdentity], client: Any, *,
                 reserve: int = RESERVE, max_calls: int | None = None,
                 read_document: Callable[[str], str] = read_notice,
                 clock: Callable[[], str] | None = None,
                 report: Callable[[str], None] = lambda line: None) -> RecordingRun:
    """Record every part not yet in the fixtures through the real source adapter.

    One change-notice call per new part. The run stops before a call when DigiKey's last
    answer left `reserve` calls or fewer in the window, when `max_calls` are spent, when
    DigiKey reports its limit or refuses the login, or when a change-notice answer carries
    no rate-limit header to go by. A later run skips the parts already saved.
    """
    now = clock or (lambda: datetime.now(timezone.utc).isoformat())
    run = RecordingRun()
    asked = 0  # change-notice calls this run

    def keep(address: str) -> None:
        """A notice already saved is not fetched again: one text per document address."""
        if address in fixtures.documents():
            return
        try:
            fixtures.save_document(address, text=read_document(address))
        except NoticeUnreadable as exc:
            fixtures.save_document(address, unreadable=exc.reason)
        except PdfReaderMissing:
            raise
        except Exception as exc:  # The part's change-notice call is spent: lose one notice, not the part.
            fixtures.save_document(address, unreadable=f"reader failed ({type(exc).__name__})")

    def reader(address: str) -> str:
        keep(address)
        return fixtures.read_document(address)

    def stop_reason() -> str | None:
        if not client.can_fetch_pcns:
            return "no DigiKey user login is configured (python -m scripts.lifecycle.digikey_login)"
        if max_calls is not None and asked >= max_calls:
            return f"the budget of {max_calls} change-notice calls for this run is spent"
        if run.quota.remaining is not None and run.quota.remaining <= reserve:
            return f"DigiKey reports {run.quota.remaining} change-notice calls left (reserve {reserve})"
        return None

    observed = hasattr(client, "response_observer")
    if observed:
        previous, client.response_observer = client.response_observer, run.quota.observe
    try:
        for position, subject in enumerate(subjects):
            name = subject["value"]
            if fixtures.has_part(subject):
                # No DigiKey call; only notices a broken-off run did not get to are fetched.
                for address in fixtures.listed_addresses(subject):
                    keep(address)
                run.already.append(name)
                continue
            run.stopped = run.stopped or stop_reason()
            if run.stopped:
                run.left.append(name)
                continue
            recording = _RecordingClient(client)
            answered = run.quota.calls.get("change_notices", 0)
            try:
                DigiKeyLifecycleSources(cast(DigiKeyClient, recording), read_document=reader)(subject)
            except ValueError:
                pass  # The adapter rejects the product answer; replay will reject it the same way.
            asked += sum(call["call"] == "product_change_notifications" for call in recording.calls)
            error = next((call["error"]["code"] for call in recording.calls
                          if "error" in call and call["error"]["type"] not in _ANSWER_ERRORS), None)
            if error:
                run.failed[name] = error
                if error not in _PART_FAILURES:
                    run.stopped = f"DigiKey answered {name} with {error}"
            else:
                fixtures.save_part(subject, recording.calls, now())
                # The adapter reads ten notices for a part; the notice-level set holds every listed one.
                for address in fixtures.listed_addresses(subject):
                    keep(address)
                run.recorded.append(name)
            report(f"{position + 1}/{len(subjects)} {name}: {error or 'recorded'}; "
                   f"change-notice calls left: {run.quota.remaining}")
            if (not run.stopped and run.quota.calls.get("change_notices", 0) > answered
                    and run.quota.remaining is None):
                run.stopped = "DigiKey's change-notice answer had no X-RateLimit-Remaining header"
    finally:
        if observed:
            client.response_observer = previous
    return run
