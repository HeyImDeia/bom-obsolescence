"""The W4 cascade: entry, successor verification, discovery, Outcome mapping.

Offline. Sources are doubles, so no test reaches the network, and the result
dicts are checked against bom_scaffold/contracts.py field by field.
"""
import json
import unittest
from pathlib import Path

from bom_scaffold.alternatives.finder import (
    Sources,
    build_sources,
    live_calls_enabled,
    run_discovery,
    validate_entry,
    verify_successors,
)
from bom_scaffold.contracts import AlternativeSearchResult, Evidence, Outcome, ReplacementCandidate
from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.clients.nexar import NexarError
from bom_scaffold.alternatives.cache import W4Cache
from bom_scaffold.alternatives.discovery import SOURCE_DIGIKEY, SOURCE_NEXAR, SOURCE_PARAMETRIC
from tests.support import FakeDigiKey, FakeNexar


FIXTURES = Path(__file__).resolve().parent / "fixtures"
ORIGINAL = {"kind": "mpn", "value": "CC2400-RTB1", "namespace": "Texas Instruments"}


def fixture(*parts: str) -> dict:
    return json.loads(FIXTURES.joinpath(*parts).read_text(encoding="utf-8"))


def product_details(
    mpn: str = "CC2400-RTB1",
    *,
    manufacturer: str = "Texas Instruments",
    status: str = "Active",
    quantity: int = 1000,
) -> dict:
    return {
        "Product": {
            "ManufacturerProductNumber": mpn,
            "Manufacturer": {"Id": 296, "Name": manufacturer},
            "ProductStatus": {"Id": 0, "Status": status},
            "QuantityAvailable": quantity,
            "ProductUrl": f"https://www.digikey.com/en/products/detail/{mpn}",
            "Parameters": [
                {"ParameterText": "Package / Case", "ValueText": "32-VFQFN"},
                {"ParameterText": "Frequency", "ValueText": "2.4GHz"},
            ],
            "Category": {"CategoryId": 37, "Name": "RF and Wireless", "ChildCategories": []},
        }
    }


def evidence_record(evidence_id: str, claim: str) -> Evidence:
    return {
        "evidence_id": evidence_id,
        "subject": ORIGINAL,
        "claim": claim,
        "source_locator": "https://www.digikey.com/pcn/1",
        "publisher": "DigiKey",
        "retrieved_at": "2026-09-18T12:00:00+00:00",
        "published_on": None,
        "effective_on": None,
        "limitations": [],
    }


def make_request(*, original=None, lifecycle_evidence=(), questions=()) -> dict:
    return {
        "original": dict(original or ORIGINAL),
        "lifecycle": {
            "status": "complete",
            "value": {
                "subject": dict(original or ORIGINAL),
                "state": "known",
                "lifecycle_label": "Not For New Designs",
                "risk_summary": "Vendor marks the part NRND.",
                "explanation": "From DigiKey's product status.",
                "evidence_ids": [record["evidence_id"] for record in lifecycle_evidence],
            },
            "issues": [],
            "evidence": list(lifecycle_evidence),
        },
        "context": {
            "scope": "RF transceiver on the Ubertooth BOM",
            "requirements": ["2.4 GHz", "QFN package"],
            "source_notes": "",
        },
        "known_specifications": [],
        "questions": list(questions),
    }


class PipelineTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.cache = W4Cache(":memory:")
        self.addCleanup(self.cache.close)

    def sources(self, *, digikey=None, nexar=None) -> Sources:
        return Sources(cache=self.cache, digikey=digikey, nexar=nexar)

    def assert_outcome_shape(self, outcome: Outcome) -> None:
        self.assertEqual(sorted(outcome), ["evidence", "issues", "status", "value"])
        self.assertIn(
            outcome["status"],
            ["complete", "partial", "failed", "unsupported", "not_attempted"],
        )
        for issue in outcome["issues"]:
            self.assertEqual(
                sorted(set(issue) - {"source_location", "evidence_ids"}),
                ["code", "kind", "message", "scope"],
            )
            self.assertIn(
                issue["kind"], ["input", "uncertainty", "unsupported", "operational"]
            )


class EntryTests(PipelineTestCase):
    def test_an_exact_mpn_with_a_manufacturer_is_supported(self) -> None:
        entry = validate_entry(make_request(), self.sources())

        self.assertTrue(entry.supported)
        self.assertEqual(entry.identity, ORIGINAL)

    def test_an_mpn_without_a_manufacturer_is_unsupported(self) -> None:
        request = make_request(
            original={"kind": "mpn", "value": "CC2400-RTB1", "namespace": None}
        )

        entry = validate_entry(request, self.sources())

        self.assertFalse(entry.supported)
        self.assertEqual(entry.issues[0]["kind"], "unsupported")
        self.assertEqual(entry.issues[0]["code"], "w4_manufacturer_unknown")

    def test_an_unsupported_kind_is_refused(self) -> None:
        request = make_request(
            original={"kind": "other", "value": "some label", "namespace": "x"}
        )

        entry = validate_entry(request, self.sources())

        self.assertFalse(entry.supported)
        self.assertEqual(entry.issues[0]["code"], "w4_identity_unsupported")

    def test_a_distributor_number_is_resolved_by_lookup(self) -> None:
        client = FakeDigiKey(product_details=product_details("ERJ-3EKF5100V",
                                                            manufacturer="Panasonic"))
        request = make_request(
            original={"kind": "distributor", "value": "P510HCT-ND", "namespace": "DigiKey"}
        )

        entry = validate_entry(request, self.sources(digikey=client))

        self.assertTrue(entry.supported)
        self.assertEqual(entry.identity["value"], "ERJ-3EKF5100V")
        self.assertEqual(entry.identity["namespace"], "Panasonic")
        self.assertTrue(entry.evidence, "the lookup that resolved it is evidence")

    def test_an_unresolvable_distributor_number_is_unsupported(self) -> None:
        client = FakeDigiKey(
            product_details=DigiKeyNoRecord("digikey_no_record", "no such record")
        )
        request = make_request(
            original={"kind": "distributor", "value": "NOT-A-SKU", "namespace": "DigiKey"}
        )

        entry = validate_entry(request, self.sources(digikey=client))

        self.assertFalse(entry.supported)
        self.assertEqual(entry.issues[0]["kind"], "unsupported")

    def test_an_unsupported_entry_ends_the_run(self) -> None:
        request = make_request(original={"kind": "other", "value": "x", "namespace": None})

        outcome = run_discovery(request, self.sources())

        self.assert_outcome_shape(outcome)
        self.assertEqual(outcome["status"], "unsupported")
        self.assertIsNone(outcome["value"])


class SuccessorTests(PipelineTestCase):
    def pcn(self, text: str) -> list[Evidence]:
        return [evidence_record("ev_pcn1", text)]

    def test_a_named_and_confirmed_successor_is_accepted(self) -> None:
        client = FakeDigiKey(product_details=product_details("CC2500-RTB1"))
        checks = verify_successors(
            [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}],
            original=ORIGINAL,
            lifecycle_evidence=self.pcn("TI recommends CC2500-RTB1 as the replacement."),
            sources=self.sources(digikey=client),
        )

        self.assertTrue(checks[0].accepted)

    def test_a_successor_not_in_the_text_is_rejected(self) -> None:
        client = FakeDigiKey(product_details=product_details("CC2500-RTB1"))
        checks = verify_successors(
            [{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}],
            original=ORIGINAL,
            lifecycle_evidence=self.pcn("This part is not recommended for new designs."),
            sources=self.sources(digikey=client),
        )

        self.assertFalse(checks[0].accepted)
        self.assertIn("verbatim", checks[0].reason)
        self.assertEqual(client.calls, [], "a rejected name is never looked up")

    def test_a_lookup_returning_another_part_is_rejected(self) -> None:
        client = FakeDigiKey(product_details=product_details("CC2530F256RHAR"))
        checks = verify_successors(
            ["CC2500-RTB1"],
            original=ORIGINAL,
            lifecycle_evidence=self.pcn("Replaced by CC2500-RTB1."),
            sources=self.sources(digikey=client),
        )

        self.assertFalse(checks[0].accepted)
        self.assertIn("CC2530F256RHAR", checks[0].reason)

    def test_a_successor_from_another_manufacturer_is_rejected(self) -> None:
        client = FakeDigiKey(
            product_details=product_details("CC2500-RTB1", manufacturer="Nordic")
        )
        checks = verify_successors(
            ["CC2500-RTB1"],
            original=ORIGINAL,
            lifecycle_evidence=self.pcn("Replaced by CC2500-RTB1."),
            sources=self.sources(digikey=client),
        )

        self.assertFalse(checks[0].accepted)
        self.assertIn("Nordic", checks[0].reason)

    def test_an_obsolete_successor_is_rejected(self) -> None:
        client = FakeDigiKey(
            product_details=product_details("CC2500-RTB1", status="Obsolete")
        )
        checks = verify_successors(
            ["CC2500-RTB1"],
            original=ORIGINAL,
            lifecycle_evidence=self.pcn("Replaced by CC2500-RTB1."),
            sources=self.sources(digikey=client),
        )

        self.assertFalse(checks[0].accepted)
        self.assertIn("Obsolete", checks[0].reason)

    def test_a_verified_successor_becomes_the_only_candidate(self) -> None:
        client = FakeDigiKey(
            product_details=product_details("CC2500-RTB1"),
            substitutions=fixture("digikey", "substitutions_populated.json"),
        )
        nexar = FakeNexar(similar_parts=fixture("nexar", "similar_parts_cc2400_rtb1.json"))
        request = make_request(
            lifecycle_evidence=self.pcn("TI recommends CC2500-RTB1 as the replacement.")
        )

        outcome = run_discovery(
            request,
            self.sources(digikey=client, nexar=nexar),
            successors=[{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}],
        )

        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(len(outcome["value"]["candidates"]), 1)
        self.assertEqual(
            outcome["value"]["candidates"][0]["proposed"]["value"], "CC2500-RTB1"
        )
        self.assertEqual(nexar.calls, [], "crosses are skipped once a successor holds")
        self.assertNotIn(
            "substitutions", [name for name, _, _ in client.calls]
        )

    def test_a_rejected_successor_lets_the_cascade_continue(self) -> None:
        client = FakeDigiKey(
            product_details=product_details("CC2500-RTB1"),
            substitutions=fixture("digikey", "substitutions_populated.json"),
        )
        request = make_request(
            lifecycle_evidence=self.pcn("No replacement is named here.")
        )

        outcome = run_discovery(
            request,
            self.sources(digikey=client),
            successors=[{"mpn": "CC2500-RTB1", "evidence_id": "ev_pcn1"}],
        )

        codes = [issue["code"] for issue in outcome["issues"]]
        self.assertIn("w4_successor_rejected", codes)
        self.assertTrue(outcome["value"]["candidates"], "discovery carried on")


def substitutes(*items: tuple[str, str]) -> dict:
    """A ProductSubstitutesResponse, field names as recorded from production."""
    return {
        "ProductSubstitutesCount": len(items),
        "ProductSubstitutes": [
            {
                "SubstituteType": substitute_type,
                "ManufacturerProductNumber": mpn,
                "Manufacturer": {"Id": 296, "Name": "Texas Instruments"},
                "DigiKeyProductNumber": f"296-{mpn}-ND",
                "QuantityAvailable": 100,
                "UnitPrice": "3.45",
                "ProductUrl": f"https://www.digikey.com/en/products/detail/{mpn}",
                "Description": "IC RF TXRX",
            }
            for mpn, substitute_type in items
        ],
        "SearchLocaleUsed": {"Site": "US", "Language": "en", "Currency": "USD"},
    }


class DiscoveryTests(PipelineTestCase):
    def test_both_sources_contribute_and_found_by_is_recorded(self) -> None:
        # CC2640F128RGZT is in the Nexar recording too, so it should merge into
        # one candidate credited to both sources.
        digikey = FakeDigiKey(
            substitutions=substitutes(
                ("CC2500-RTB1", "Direct"), ("CC2640F128RGZT", "Similar")
            )
        )
        nexar = FakeNexar(similar_parts=fixture("nexar", "similar_parts_cc2400_rtb1.json"))

        outcome = run_discovery(
            make_request(), self.sources(digikey=digikey, nexar=nexar)
        )

        self.assertEqual(outcome["status"], "complete")
        candidates = outcome["value"]["candidates"]
        proposed = [c["proposed"]["value"] for c in candidates]
        self.assertEqual(proposed[0], "CC2500-RTB1", "a Direct substitute leads")
        self.assertIn("CC2540F256RHAR", proposed, "Nexar-only candidates survive")

        shared = next(c for c in candidates if c["proposed"]["value"] == "CC2640F128RGZT")
        self.assertIn(SOURCE_DIGIKEY, shared["reason"])
        self.assertIn(SOURCE_NEXAR, shared["reason"])

    def test_a_long_cross_list_can_crowd_out_the_other_source(self) -> None:
        # Ranking is by SubstituteType, not by source agreement, so 52 typed
        # DigiKey substitutes fill the cap before Nexar's untyped similar parts
        # are reached. Worth knowing: it is the cap, not a lost source.
        digikey = FakeDigiKey(
            substitutions=fixture("digikey", "substitutions_populated.json")
        )
        nexar = FakeNexar(similar_parts=fixture("nexar", "similar_parts_cc2400_rtb1.json"))

        outcome = run_discovery(
            make_request(), self.sources(digikey=digikey, nexar=nexar)
        )

        proposed = [c["proposed"]["value"] for c in outcome["value"]["candidates"]]
        self.assertEqual(len(proposed), 8)
        self.assertNotIn("CC2640F128RGZT", proposed)
        self.assertIn(
            "w4_candidates_truncated", [issue["code"] for issue in outcome["issues"]]
        )

    def test_one_source_failing_is_partial_and_keeps_the_other(self) -> None:
        digikey = FakeDigiKey(
            substitutions=fixture("digikey", "substitutions_populated.json")
        )
        nexar = FakeNexar(
            similar_parts=NexarError("nexar_quota_exceeded", "allowance exhausted")
        )

        outcome = run_discovery(
            make_request(), self.sources(digikey=digikey, nexar=nexar)
        )

        self.assert_outcome_shape(outcome)
        self.assertEqual(outcome["status"], "partial")
        self.assertTrue(outcome["value"]["candidates"])
        self.assertIn(
            "nexar_quota_exceeded", [issue["code"] for issue in outcome["issues"]]
        )
        self.assertIn(
            f"invoke_alternative_finder:crosses:{SOURCE_NEXAR}",
            [issue["scope"] for issue in outcome["issues"]],
        )

    def test_every_source_failing_is_failed(self) -> None:
        digikey = FakeDigiKey(
            substitutions=DigiKeyError("digikey_unavailable", "service down")
        )
        nexar = FakeNexar(similar_parts=NexarError("nexar_unavailable", "unreachable"))

        outcome = run_discovery(
            make_request(), self.sources(digikey=digikey, nexar=nexar)
        )

        self.assertEqual(outcome["status"], "failed")
        self.assertIsNone(outcome["value"])
        self.assertEqual(
            sorted(issue["code"] for issue in outcome["issues"]),
            ["digikey_unavailable", "nexar_unavailable"],
        )

    def test_an_empty_search_is_complete_with_an_explanation(self) -> None:
        digikey = FakeDigiKey(substitutions=fixture("digikey", "substitutions.json"))
        nexar = FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}})

        outcome = run_discovery(
            make_request(), self.sources(digikey=digikey, nexar=nexar)
        )

        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["value"]["candidates"], [])
        explanation = " ".join(outcome["value"]["unresolved_questions"])
        self.assertIn("no alternatives", explanation)

    def test_parametric_results_join_the_merge_below_crosses(self) -> None:
        # The case the architecture is built around: DigiKey lists no
        # substitutes, so parametric search is the only path to a candidate.
        digikey = FakeDigiKey(
            substitutions=fixture("digikey", "substitutions.json"),
            keyword_search=fixture("digikey", "keyword_search_parametric.json"),
        )
        nexar = FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}})

        outcome = run_discovery(
            make_request(),
            self.sources(digikey=digikey, nexar=nexar),
            parametric_filters={306: ["73260"]},
            parametric_category_id=879,
        )

        self.assertEqual(outcome["status"], "complete")
        self.assertTrue(outcome["value"]["candidates"])
        self.assertIn(
            SOURCE_PARAMETRIC, outcome["value"]["candidates"][0]["reason"]
        )

    def test_a_parametric_hit_never_outranks_a_substitute(self) -> None:
        digikey = FakeDigiKey(
            substitutions=substitutes(("CC2500-RTB1", "Similar")),
            keyword_search=fixture("digikey", "keyword_search_parametric.json"),
        )
        nexar = FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}})

        outcome = run_discovery(
            make_request(),
            self.sources(digikey=digikey, nexar=nexar),
            parametric_filters={306: ["73260"]},
            parametric_category_id=879,
        )

        self.assertEqual(
            outcome["value"]["candidates"][0]["proposed"]["value"], "CC2500-RTB1"
        )

    def test_truncation_is_reported_without_making_the_run_partial(self) -> None:
        # A deliberate decision: the cap is a designed bound applied after a
        # defined ordering, not a fault, and partial is reserved for a source
        # or the model failing. Commodity parts truncate on every ordinary run.
        digikey = FakeDigiKey(
            substitutions=fixture("digikey", "substitutions_populated.json")
        )
        nexar = FakeNexar(similar_parts={"data": {"supMultiMatch": [{"parts": []}]}})

        outcome = run_discovery(
            make_request(original={"kind": "mpn", "value": "GRM1885C1H330GA01D",
                                   "namespace": "Murata Electronics"}),
            self.sources(digikey=digikey, nexar=nexar),
        )

        self.assertEqual(outcome["status"], "complete")
        truncation = next(
            issue for issue in outcome["issues"]
            if issue["code"] == "w4_candidates_truncated"
        )
        self.assertEqual(truncation["kind"], "uncertainty")
        # The message must name what was found, kept and dropped, since that
        # visibility is what justifies keeping the status complete.
        self.assertIn("8", truncation["message"])
        self.assertIn("were not carried forward", truncation["message"])
        self.assertEqual(len(outcome["value"]["candidates"]), 8)

    def test_live_calls_are_off_without_the_flag(self) -> None:
        outcome = run_discovery(make_request(), self.sources())

        self.assertEqual(outcome["status"], "failed")
        self.assertEqual(
            sorted({issue["code"] for issue in outcome["issues"]}),
            ["w4_live_calls_disabled"],
        )

    def test_build_sources_makes_no_client_without_the_flag(self) -> None:
        sources, issues = build_sources(self.cache, allow_live=False)

        self.assertIsNone(sources.digikey)
        self.assertIsNone(sources.nexar)
        self.assertEqual(issues, [])
        self.assertFalse(live_calls_enabled())


class ContractShapeTests(PipelineTestCase):
    def outcome(self) -> Outcome[AlternativeSearchResult]:
        digikey = FakeDigiKey(
            substitutions=fixture("digikey", "substitutions_populated.json")
        )
        nexar = FakeNexar(similar_parts=fixture("nexar", "similar_parts_cc2400_rtb1.json"))
        return run_discovery(make_request(), self.sources(digikey=digikey, nexar=nexar))

    def test_result_uses_exactly_the_contract_field_names(self) -> None:
        value = self.outcome()["value"]

        self.assertEqual(
            sorted(value),
            ["candidates", "explanations", "missing_information", "unresolved_questions"],
        )
        self.assertEqual(
            sorted(AlternativeSearchResult.__annotations__), sorted(value)
        )

    def test_candidates_use_exactly_the_contract_field_names(self) -> None:
        for candidate in self.outcome()["value"]["candidates"]:
            self.assertEqual(
                sorted(candidate), sorted(ReplacementCandidate.__annotations__)
            )

    def test_evidence_uses_exactly_the_contract_field_names(self) -> None:
        for record in self.outcome()["evidence"]:
            self.assertEqual(sorted(record), sorted(Evidence.__annotations__))

    def test_every_candidate_has_an_explanation_and_a_gap_list(self) -> None:
        value = self.outcome()["value"]

        for candidate in value["candidates"]:
            self.assertIn(candidate["candidate_id"], value["explanations"])
            self.assertIn(candidate["candidate_id"], value["missing_information"])

    def test_every_evidence_id_resolves_in_the_outcome(self) -> None:
        outcome = self.outcome()
        carried = {record["evidence_id"] for record in outcome["evidence"]}

        for candidate in outcome["value"]["candidates"]:
            for evidence_id in candidate["evidence_ids"]:
                self.assertIn(evidence_id, carried)

    def test_matching_evidence_ids_carry_matching_content(self) -> None:
        outcome = self.outcome()
        by_id: dict[str, Evidence] = {}
        for record in outcome["evidence"]:
            if record["evidence_id"] in by_id:
                self.assertEqual(by_id[record["evidence_id"]], record)
            by_id[record["evidence_id"]] = record

    def test_every_evidence_record_is_dated(self) -> None:
        for record in self.outcome()["evidence"]:
            self.assertTrue(record["retrieved_at"])
            self.assertIn("+", record["retrieved_at"])

    def test_candidate_ids_are_unique(self) -> None:
        candidates = self.outcome()["value"]["candidates"]
        ids = [candidate["candidate_id"] for candidate in candidates]
        self.assertEqual(len(ids), len(set(ids)))


if __name__ == "__main__":
    unittest.main()
