# DigiKey Fixtures

Recorded production responses from DigiKey Product Information V4 (`api.digikey.com`, 2026-09-18). Auth headers and tokens are omitted, and `AccountIdUsed` / `CustomerIdUsed` in `product_details.json` are zeroed.

| File | Query | Covers |
|---|---|---|
| `product_details.json` | `CC2400-RTB1` | `Not For New Designs` status, 18 parameters, category 37 → 879 |
| `substitutions.json` | `CC2400-RTB1-ND` | Empty `ProductSubstitutes: []` with no count key |
| `substitutions_populated.json` | `GRM1885C1H330GA01D` | 52 substitutes across Direct/Upgrade/Similar/Parametric types with duplicate MPNs |
| `keyword_search.json` | `CC2400-RTB1` (limit 5) | `ExactMatches` and sparse `FilterOptions` |
| `category_filter_options.json` | Category 879 | Full-size filter response (21 filters, 5,179 products) for pruning tests |
| `keyword_search_parametric.json` | Category 879 + filter | Narrowed to 1 result with empty `AppliedParametricFiltersDto` |
| `not_found.json` | `W4-NO-SUCH-PART-0000` | 404 `DKProblemDetails` payload (`DigiKeyNoRecord`) |
