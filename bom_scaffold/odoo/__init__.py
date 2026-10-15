"""Odoo integration: check Odoo BOMs and write the findings back to Odoo.

``client`` talks to Odoo, ``schema`` adds the custom fields, ``bom_source``
exports a BOM for ingestion, ``writeback`` stores results on products and the
BOM, and ``sync`` runs the whole check. ``scripts/odoo_sync.py`` is the CLI.
"""
