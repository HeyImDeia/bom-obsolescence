# Integration notes

This log records integration-owned changes to workstream code and why they were
needed. Feature details remain in their linked GitHub issues and commits.

## Wave 0

- Moved `lifecycle/digikey.py` and `lifecycle/digikey_tokens.py` to the package
  root. The client combines W3 lifecycle operations with W4 search and
  substitution operations, so its location now reflects shared ownership.
- Updated W3, W4, tests, the login helper and interface documentation to use the
  shared import path. Behaviour is unchanged; the 613-test suite still passes
  with the same seven environment-dependent skips.

