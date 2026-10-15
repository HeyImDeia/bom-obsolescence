"""PCN documents: fetch a notice PDF from DigiKey's document host and read it.

Python-only (PRD R2, R5, R7-R9, R12). PDF text is untrusted data: this module
extracts header fields and a details excerpt with a small layout table and never
interprets the text otherwise. `pypdf` is imported lazily, here only.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from io import BytesIO
import re
import time
from typing import Any, Literal, TypeGuard
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .pcn_classifier import MAX_EXCERPT, candidate_sentences, normalize


PCN_DOCUMENT_HOST = "mm.digikey.com"
TIMEOUT_SECONDS = 10.0
MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 40


class NoticeUnreadable(Exception):
    """A notice document could not be used; `reason` is safe to show."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class PdfReaderMissing(Exception):
    """pypdf is not installed; no notice can be read."""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req: Any, fp: Any, code: int, msg: str, headers: Any, newurl: str) -> None:
        return None


def approved_document_url(url: Any) -> TypeGuard[str]:
    if not isinstance(url, str):
        return False
    parts = urlsplit(url)
    return (parts.scheme == "https" and parts.hostname == PCN_DOCUMENT_HOST and parts.port in (None, 443)
            and parts.username is None and parts.password is None and not parts.fragment
            and not re.search(r"[\s\\\x00-\x1f\x7f]", url))


def fetch_document(url: str) -> bytes:
    """R5/R9: approved host only, no redirects, 10 s overall, at most 5 MB."""
    if not approved_document_url(url):
        raise NoticeUnreadable("link is not on the approved document host")
    deadline = time.monotonic() + TIMEOUT_SECONDS
    request = Request(url, headers={"Accept": "application/pdf"})
    try:
        with build_opener(_NoRedirect()).open(request, timeout=TIMEOUT_SECONDS) as response:
            length = response.headers.get("Content-Length")
            if length and length.isdigit() and int(length) > MAX_BYTES:
                raise NoticeUnreadable("document is larger than 5 MB")
            chunks, size = [], 0
            while chunk := response.read(64 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise NoticeUnreadable("document is larger than 5 MB")
                if time.monotonic() > deadline:
                    raise NoticeUnreadable("download timed out")
                chunks.append(chunk)
    except HTTPError as exc:
        raise NoticeUnreadable("download was redirected" if 300 <= exc.code < 400
                               else f"download failed with HTTP {exc.code}") from exc
    except (TimeoutError, URLError, OSError) as exc:
        timed_out = isinstance(exc, TimeoutError) or isinstance(getattr(exc, "reason", None), TimeoutError)
        raise NoticeUnreadable("download timed out" if timed_out else "document host could not be reached") from exc
    return b"".join(chunks)


def extract_text(data: bytes) -> str:
    """R12: pypdf, imported here only. At most 40 pages; no text is a failure."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:
        raise PdfReaderMissing() from exc
    try:
        reader = PdfReader(BytesIO(data))
        if len(reader.pages) > MAX_PAGES:
            raise NoticeUnreadable(f"document has more than {MAX_PAGES} pages")
        text = "\n".join(page.extract_text() or "" for page in reader.pages)
    except NoticeUnreadable:
        raise
    except Exception as exc:  # Untrusted file: any parser failure is per notice.
        raise NoticeUnreadable("document is not a readable PDF") from exc
    if not text.strip():
        raise NoticeUnreadable("document has no extractable text")
    return text


def read_notice(url: str) -> str:
    return extract_text(fetch_document(url))


# ---------------------------------------------------------------- layouts (R8)

Layout = Literal["ti_pcn", "ti_pdn", "microchip", "generic"]
_DATE = r"([A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}[- ][A-Za-z]{3,9}[- ]\d{4})"


@dataclass(frozen=True)
class _LayoutRule:
    detect: str
    number: str
    published: str
    effective: str
    title: str
    start: str
    end: str


# End markers are headings alone on their line; "Product Affected" also occurs in sentences.
_LAYOUTS: dict[Layout, _LayoutRule] = {
    "ti_pdn": _LayoutRule(
        detect=r"PDN Number:", number=r"PDN Number:\s*([\w.-]+)", published=r"PDN Date:\s*" + _DATE,
        effective=r"Last date to ship:\s*" + _DATE, title=r"Title:\s*(.+?)\s*(?:Customer Contact:|\n)",
        start=r"Product Discontinuance Notification Details", end=r"\n[ \t]*Products? Affected[ \t]*:?[ \t]*\n"),
    "ti_pcn": _LayoutRule(
        detect=r"PCN Number:[\s\S]*PCN Details", number=r"PCN Number:\s*([\w.-]+)",
        published=r"PCN Date:\s*" + _DATE, effective=r"Proposed 1st Ship Date:\s*" + _DATE,
        title=r"Title:\s*([\s\S]+?)\s*Customer Contact:",
        start=r"PCN Details", end=r"\n[ \t]*Products? Affected[ \t]*:?[ \t]*\n"),
    # Older Microchip PDFs extract as "Product Change Notification\n:\n DSNO-..." or "... / JAON-...".
    "microchip": _LayoutRule(
        detect=r"Product Change Notification\s*[:/][\s\S]*Microchip",
        number=r"Product Change Notification\s*[:/]\s*([A-Z0-9][\w.-]+)",
        published=r"\bDate:\s*" + _DATE, effective=r"Estimated First Ship Date:\s*" + _DATE,
        title=r"Notification Subject:\s*([\s\S]+?)\s*\n\s*(?:Affected CPNs|Notification Text)\s*:",
        start=r"Description of Changes?\s*:",
        end=r"\n[ \t]*(?:Timetable Summary|Method to Identify Change)[ \t]*:"),
}
# Page footers only: whole lines carrying the notice number, never body sentences.
_FOOTER = re.compile(r"(?m)^[ \t]*Texas Instruments,? Incorporated\s+(?:TI Information.*)?P[CD]N#.*$")


@dataclass
class NoticeText:
    layout: Layout
    pcn_number: str | None
    title: str | None
    published_on: str | None
    effective_on: str | None
    excerpt: str
    coverage: Literal["exact", "family", "none"]
    # Quotable sentences of the excerpt, split while the PDF line breaks are still there.
    sentences: list[str] = field(default_factory=list)


def parse_date(raw: str | None) -> str | None:
    if not raw:
        return None
    words = raw.replace(",", " ").replace("-", " ").replace(".", " ").split()
    if len(words) != 3:
        return None
    if words[0].isdigit():
        words = [words[1], words[0], words[2]]
    words[0] = words[0][:3].title()
    try:
        return datetime.strptime(" ".join(words), "%b %d %Y").date().isoformat()
    except ValueError:
        return None


def parse_notice(text: str, mpn: str) -> NoticeText:
    """R2/R7/R8: header fields from the layout table and the details excerpt."""
    layout: Layout = next((name for name, rule in _LAYOUTS.items() if re.search(rule.detect, text)), "generic")
    coverage = mpn_coverage(text, mpn)
    if layout == "generic":
        excerpt = normalize(text)[:MAX_EXCERPT]
        return NoticeText(layout, None, None, None, None, excerpt, coverage, _sentences(text, excerpt))
    rule = _LAYOUTS[layout]

    def header(pattern: str) -> str | None:
        found = re.search(pattern, text)
        return normalize(found.group(1)) if found else None

    start = re.search(rule.start, text)
    body = text
    if start:
        end = re.compile(rule.end).search(text, start.end())
        body = text[start.start():end.start() if end else None]
    body = _FOOTER.sub("", body)
    excerpt = normalize(body)[:MAX_EXCERPT]
    title = header(rule.title)
    return NoticeText(layout, header(rule.number), title[:300] if title else None, parse_date(header(rule.published)),
                      parse_date(header(rule.effective)), excerpt, coverage, _sentences(body, excerpt))


def _sentences(body: str, excerpt: str) -> list[str]:
    """Only sentences the excerpt holds whole: the cut at MAX_EXCERPT can end inside one."""
    return [sentence for sentence in candidate_sentences(body) if sentence in excerpt]


def mpn_coverage(text: str, mpn: str) -> Literal["exact", "family", "none"]:
    """R7: exact MPN, a family name that the MPN starts with, or no match (full text)."""
    upper = text.upper()
    target = mpn.strip().upper()
    if re.search(rf"(?<![A-Z0-9]){re.escape(target)}(?![A-Z0-9-])", upper):
        return "exact"
    for token in set(re.findall(r"[A-Z0-9][A-Z0-9-]{3,}", upper)):
        token = token.rstrip("-")
        if (len(token) >= 5 and target.startswith(token) and re.search(r"[A-Z]", token)
                and re.search(r"\d", token)):
            return "family"
    return "none"
