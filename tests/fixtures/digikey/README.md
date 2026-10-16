Recorded DigiKey Product Information V4 responses. Requests carry one product
number or one keyword query; tokens and headers are never recorded here.

Recorded 2026-09-18 against **production** (`api.digikey.com`), so this is real
catalogue data, not sandbox samples. The sandbox app refused every V4 path with
HTTP 403 `"The supplied client credentials are not authorized to perform this
request."`, and the same credentials on production before approval returned
HTTP 401 `"clientId invalid for requested resource"`.

| File | Call | What it pins |
|---|---|---|
| `product_details.json` | `CC2400-RTB1` | `ProductStatus = "Not For New Designs"`, 18 `Parameters`, and the category chain 37 *RF and Wireless* -> 879 *RF Transceiver ICs* |
| `substitutions.json` | `CC2400-RTB1-ND` | The **empty** case: `ProductSubstitutes: []` and no `ProductSubstitutesCount` key at all |
| `substitutions_populated.json` | `GRM1885C1H330GA01D` | 52 substitutes, `SubstituteType` of `Direct` / `Upgrade` / `Similar` / `Parametric Equivalent`, with the same MPN repeated per variation |
| `keyword_search.json` | `CC2400-RTB1`, limit 5 | `KeywordResponse` with `ExactMatches`, and `FilterOptions` carrying only the keys the response actually uses |
| `category_filter_options.json` | category 879, empty keywords | Parametric call 1: 21 filters over 5179 products, value lists up to 250 entries. Kept at full size because M5's pruning has to be tested at real scale |
| `keyword_search_parametric.json` | category 879 + one filter | Parametric call 2: the filter cut 5179 products to 1, while `AppliedParametricFiltersDto` stayed empty |
| `not_found.json` | `W4-NO-SUCH-PART-0000` | `DKProblemDetails` 404 body behind `DigiKeyNoRecord` |
| `keyword_search_two_manufacturers.json` | `LM358DR` | **Constructed, not recorded**: one part number under two manufacturers (Texas Instruments and ROHM, as a live search on 2026-10-16 named them), for the tie-break rule |
| `keyword_search_multi_source.json` | `1N5819` | **Constructed, not recorded**: a multi-source part, where the `1N58` prefix rule names no single company and so cannot decide |

The last two are fixtures, not recordings: they are built to the shape of
`keyword_search.json` with only the fields the manufacturer lookup reads
(`ExactMatches`/`Products`, each with `ManufacturerProductNumber`, `Manufacturer.Name`
and `ProductUrl`), and each carries a `_note` saying so. They exist to pin behaviour
that a recording cannot be relied on to reproduce on demand; they are never evidence
about a part. Everything above them was recorded live.

`AccountIdUsed` and `CustomerIdUsed` in `product_details.json` are zeroed: DigiKey echoes the caller's own account number back in the response, and that is not ours to publish. Nothing else is altered.
