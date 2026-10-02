"""BOM obsolescence: read a BOM, check part lifecycles, find and check replacements.

- bom/           reading BOM files and preparing part identity
- lifecycle/     lifecycle lookups, Evidence Researcher and lifecycle interpretation
- alternatives/  the Alternative Finder: candidate discovery, model and cache
- clients/       DigiKey, Nexar and model endpoint clients
- integration.py coordinate_bom, the per-line workflow
- assessment.py  Python checks of candidates against requirements
- reporting.py   the run report
- ui_server.py   local web server for the UI in ui/
- contracts.py   shared types; settings.py loads local settings
"""
