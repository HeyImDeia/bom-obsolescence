"""Vendor-link identity: read a product link, name the part, find its MPN.

A BOM row whose only identifier is a retail listing (Amazon, AliExpress,
Adafruit, rpilocator) carries no manufacturer part number, so lifecycle lookup
has nothing to look up. This package turns such a row into a name and, when
DigiKey agrees, into a real MPN.

- fetch.py     HTTP: browser headers, timeout, size cap, robots, per-host delay.
               The only module in the pipeline that opens a socket to a retail site.
- identify.py  page text -> product name (JSON-LD, og:title, <title>, URL rules)
- resolve.py   product name -> DigiKey keyword match -> MPN + provenance
- cache.py     SQLite cache of fetched pages (sources_cache.sqlite3)

Retail pages supply a NAME and never an MPN. Only ``resolve.py``, against
DigiKey, produces a part number.
"""
