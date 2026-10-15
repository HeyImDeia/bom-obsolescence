"""Reading a retail page: what component is this listing actually selling.

Layer 2 of three. It turns page text into a product NAME, in the order the
sites actually publish one: JSON-LD, then ``og:title``, then ``<title>``. A
per-host URL rule adds the marketplace's own identifier as a last resort.

**This module cannot return a part number, and that is the point.** An Amazon
link's ``B00IRVQ0F8`` is ten characters of letters and digits; it passes
``identity_rules.mpn_shaped`` and would sail into lifecycle lookup as though a
distributor had confirmed it. So there is no MPN field here to put it in. A
vendor identifier is carried in ``vendor_identifier``, which is provenance for
review and is never fed to a lookup. Only ``resolve.py``, matching against
DigiKey, can produce an MPN.

The extraction is deliberately narrow. Retail pages also publish prices, stock
and shipping, none of which bears on obsolescence; what matters is the name of
the thing, and secondarily whether we can point at where that name came from.

Marketing pages lie in one specific way worth guarding: a blocked or failed
request still returns a page, with ``og:title`` reading "Just a moment..." or
"Attention Required!". Those are not product names, and scoring them against
DigiKey would manufacture a match out of a Cloudflare interstitial, so they are
rejected here.
"""
from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit

from .fetch import VendorPage


# Per-host URL rules. The label names the marketplace for the report; the
# pattern reads the site's own identifier out of the path. None of these is a
# part number, whatever it looks like.
SITE_RULES: tuple[tuple[str, re.Pattern[str], re.Pattern[str] | None], ...] = (
    ("Amazon", re.compile(r"(^|\.)amazon\.[a-z.]{2,}$", re.I),
     re.compile(r"/(?:dp|gp/product|gp/aw/d|product)/([A-Z0-9]{10})(?:[/?#]|$)", re.I)),
    ("AliExpress", re.compile(r"(^|\.)aliexpress\.[a-z.]{2,}$", re.I),
     re.compile(r"/(?:item|i)/(\d+)(?:\.html)?(?:[/?#]|$)", re.I)),
    ("Alibaba", re.compile(r"(^|\.)alibaba\.com$", re.I),
     re.compile(r"/product-detail/[^/?#]*_(\d+)\.html", re.I)),
    ("Adafruit", re.compile(r"(^|\.)adafruit\.com$", re.I),
     re.compile(r"/product/(\d+)", re.I)),
    ("rpilocator", re.compile(r"(^|\.)rpilocator\.com$", re.I), None),
)

# JSON-LD nodes that describe the thing on sale, as opposed to the site, the
# breadcrumb trail or the seller.
_PRODUCT_TYPES = frozenset({
    "product", "productgroup", "individualproduct", "itempage",
    "offer", "aggregateoffer", "vehicle", "book", "softwareapplication",
})

# Amazon's <title> is "Amazon.com: <name> : <category>"; its og:title is not.
_AMAZON_PREFIX = re.compile(r"^\s*amazon\.[a-z.]{2,}\s*[:\-]\s*", re.I)

# A retail <title> often appends a marketing tail after a bar: Amazon stuffs it
# with search keywords, other shops just sign it. The head is the product name.
_MARKETPLACE_TAIL = " | "
# Only cut when a real name precedes the bar, so a short one survives intact.
_MIN_TAIL_HEAD = 10

# A page that failed politely. None of these names a component, and every one
# of them would match something on a keyword search.
_PLACEHOLDER_NAMES = frozenset({
    "amazon.com", "amazon.co.uk", "aliexpress.com", "alibaba.com",
    "adafruit industries", "robot check", "access denied", "attention required",
    "just a moment", "just a moment...", "page not found", "not found",
    "error", "403 forbidden", "404 not found", "sorry! something went wrong",
})
_PLACEHOLDER_PATTERNS = (
    re.compile(r"^attention required!?\s*\|?", re.I),
    re.compile(r"^just a moment", re.I),
    re.compile(r"^(access denied|forbidden|unauthorized)\b", re.I),
    re.compile(r"^(page|product)?\s*not found\b", re.I),
    re.compile(r"^robot check\b", re.I),
)


@dataclass(frozen=True)
class VendorIdentity:
    """What one vendor page says it is selling.

    ``product_name`` is what later layers match against a real catalogue, and
    it is the only field that leaves this module. ``vendor_identifier`` is the
    marketplace's own key (an ASIN, an item id) kept so a person reviewing a
    proposed match can open the same page again. ``raw`` records the metadata
    the name came from, for the evidence trail.
    """

    host: str
    site: str | None
    product_name: str | None
    source_field: str
    vendor_identifier: str | None
    canonical_url: str | None
    title: str | None
    og_title: str | None
    raw: dict[str, str] = field(default_factory=dict)


class _Metadata(HTMLParser):
    """Collect the three things a product page publishes about itself."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.json_ld: list[str] = []
        self.title_parts: list[str] = []
        self.canonical_url: str | None = None
        self._capturing: str | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = {name.lower(): (value or "") for name, value in attrs}
        if tag == "meta":
            key = (attributes.get("property") or attributes.get("name") or "").strip().lower()
            content = attributes.get("content", "").strip()
            # First wins: a page that repeats a tag is usually appending a
            # later, less specific copy.
            if key and content and key not in self.meta:
                self.meta[key] = content
        elif tag == "script":
            if attributes.get("type", "").strip().lower() == "application/ld+json":
                self._capturing = "json"
        elif tag == "title":
            self._capturing = "title"
        elif tag == "link":
            relation = attributes.get("rel", "").lower()
            href = attributes.get("href", "").strip()
            if "canonical" in relation and href and not self.canonical_url:
                self.canonical_url = href

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def handle_data(self, data: str) -> None:
        if self._capturing == "json":
            self.json_ld.append(data)
        elif self._capturing == "title":
            self.title_parts.append(data)

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "title"):
            self._capturing = None

    @property
    def title(self) -> str | None:
        text = "".join(self.title_parts).strip()
        return text or None


def identify_page(page: VendorPage) -> VendorIdentity:
    """Identify the listing behind a fetched page."""
    return identify_html(page.text, page.final_url)


def identify_html(text: str, url: str) -> VendorIdentity:
    """Read a product name and a marketplace identifier out of one page.

    Never raises on malformed markup: a page we cannot parse still tells us its
    host, which is the honest answer.
    """
    metadata = _parse(text)
    site, vendor_identifier = _site_and_identifier(url)
    host = _host_of(url)

    candidates: list[tuple[str, str]] = []
    for name in _json_ld_product_names(metadata.json_ld):
        candidates.append((name, "json-ld"))
    if metadata.meta.get("og:title"):
        candidates.append((metadata.meta["og:title"], "og:title"))
    if metadata.title:
        candidates.append((metadata.title, "<title>"))

    product_name: str | None = None
    source_field = ""
    for raw_name, source in candidates:
        cleaned = clean_product_name(raw_name, site)
        if cleaned is not None:
            product_name, source_field = cleaned, source
            break

    raw = {
        key: value for key, value in (
            ("og:title", metadata.meta.get("og:title")),
            ("title", metadata.title),
            ("json-ld", candidates[0][0] if candidates and candidates[0][1] == "json-ld" else None),
            ("canonical", metadata.canonical_url),
        ) if value
    }
    return VendorIdentity(
        host=host, site=site, product_name=product_name, source_field=source_field,
        vendor_identifier=vendor_identifier, canonical_url=metadata.canonical_url,
        title=metadata.title, og_title=metadata.meta.get("og:title"), raw=raw,
    )


def clean_product_name(text: str, site: str | None) -> str | None:
    """A marketplace's title reduced to the product name, or None if it is not one."""
    name = " ".join(html.unescape(text).split()).strip()
    if site == "Amazon":
        name = _AMAZON_PREFIX.sub("", name)
        # "<name> : <category>". Split on a spaced colon so a part number with
        # a colon inside it (Micron's MT41K256M16HA-125:E) survives.
        name = name.split(" : ")[0].strip()
    head = name.split(_MARKETPLACE_TAIL, 1)[0].strip()
    if len(head) >= _MIN_TAIL_HEAD:
        name = head
    if not name or len(name) < 3:
        return None
    if name.casefold().strip(" .!") in _PLACEHOLDER_NAMES:
        return None
    if any(pattern.match(name) for pattern in _PLACEHOLDER_PATTERNS):
        return None
    return name


def _parse(text: str) -> _Metadata:
    metadata = _Metadata()
    try:
        metadata.feed(text)
        metadata.close()
    except Exception:
        # Malformed markup is not a reason to lose an otherwise good page; the
        # parser is tolerant, and whatever it collected before giving up stands.
        pass
    return metadata


def _host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def _site_and_identifier(url: str) -> tuple[str | None, str | None]:
    """The marketplace's label and its own key for this listing, if both exist."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    path = (parts.path or "") + (f"?{parts.query}" if parts.query else "")
    for label, host_pattern, path_pattern in SITE_RULES:
        if not host_pattern.search(host):
            continue
        if path_pattern is None:
            return label, None
        found = path_pattern.search(path)
        if found:
            identifier = next((group for group in found.groups() if group), None)
            return label, identifier.upper() if label == "Amazon" and identifier else identifier
        return label, None
    return None, None


def _json_ld_product_names(blocks: list[str]) -> list[str]:
    """Product names from JSON-LD, most specific first.

    Only nodes typed as a product, offer or item page count. A site's own
    ``WebSite`` or ``BreadcrumbList`` node also has a ``name``, and taking that
    would name the shop instead of the part.
    """
    preferred: list[str] = []
    typed_with_name: list[str] = []
    for block in blocks:
        try:
            data = json.loads(block)
        except (ValueError, TypeError):
            continue
        for node in _walk(data):
            if not isinstance(node, dict):
                continue
            name = _node_name(node)
            if name is None:
                continue
            if _node_types(node) & _PRODUCT_TYPES:
                preferred.append(name)
            elif "@type" not in node:
                typed_with_name.append(name)
    return preferred or typed_with_name


def _walk(value: object):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _node_name(node: dict) -> str | None:
    for key in ("name", "title"):
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _node_types(node: dict) -> set[str]:
    kinds = node.get("@type")
    if kinds is None:
        return set()
    if isinstance(kinds, str):
        kinds = [kinds]
    if not isinstance(kinds, list):
        return set()
    return {str(kind).lower() for kind in kinds}
