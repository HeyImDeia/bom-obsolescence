"""The researcher's model-free steps, used the way a second runner uses them."""
import json
import unittest

from bom_scaffold.clients.model_client import ModelClientError
from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.lifecycle.evidence_records import SourceBatch
from bom_scaffold.lifecycle.research_steps import (
    ResearchFailure, assemble, checked_request, failed, finished, model_call, search_sources, source_records,
)

from .test_evidence_researcher import NOW, SOURCE, record, request, subject


class ModelFreeRunner:
    """The smallest second runner: the shared steps and nothing else."""
    def __init__(self, search, **notes):
        self.search = search
        self.notes = notes

    def invoke(self, raw):
        issues = []
        try:
            research = checked_request(raw)
            batch, issues = search_sources(self.search, research["subject"])
            records = source_records(batch, frozenset({"manufacturer.example", "distributor.example"}))
            counter = iter(range(20))
            result = assemble(research, records, batch.limitations, lambda: f"ev_{next(counter)}", **self.notes)
            return finished(result, issues)
        except ResearchFailure as exc:
            return failed(exc.code, issues)


class SharedStepsTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def invoke(self, search, supplied=None, **notes):
        configure_evidence_researcher(ModelFreeRunner(search, **notes))
        return invoke_evidence_researcher(request() if supplied is None else supplied)

    def test_a_runner_without_a_model_returns_python_built_research(self):
        stock = record(record_id="r2", authority="distributor", category="availability", lifecycle_status=None,
                       claim="Distributor has 100 in stock.", source_locator="https://distributor.example/ABC123",
                       limitations=["Stock is a snapshot."])
        other = record(record_id="wrong", subject={**subject(), "value": "ABC124"})
        outcome = self.invoke(lambda _: SourceBatch([record(), stock, other], limitations=["One source was skipped."]))
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["issues"], [])
        self.assertEqual(outcome["evidence"], outcome["value"]["findings"])
        self.assertEqual(outcome["value"], {
            "findings": [
                {"evidence_id": "ev_0", "subject": subject(),
                 "claim": "The manufacturer reports Discontinued for ABC123.", "source_locator": SOURCE,
                 "publisher": "Example Semi", "retrieved_at": NOW, "published_on": "2026-08-01",
                 "effective_on": "2027-01-31", "limitations": []},
                {"evidence_id": "ev_1", "subject": subject(),
                 "claim": "Distributor has 100 in stock.", "source_locator": "https://distributor.example/ABC123",
                 "publisher": "Example Semi", "retrieved_at": NOW, "published_on": "2026-08-01",
                 "effective_on": "2027-01-31", "limitations": ["Stock is a snapshot."]}],
            "conflicts": [],
            "missing_information": [],
            "limitations": [
                "One source was skipped.", "Stock is a snapshot.",
                "Distributor status is distributor-scoped, not a manufacturer lifecycle declaration.",
                "Stock and orderability describe availability, not lifecycle status."],
            "unresolved_questions": [],
            "identity_mismatches": [
                'wrong: source subject {"kind": "mpn", "namespace": "Example Semi", "value": "ABC124"} differs '
                "from the requested subject. Source: " + SOURCE],
            "pcn_classifications": []})

    def test_runner_notes_join_python_lines_without_repeats(self):
        declaration = "This search did not obtain an explicit manufacturer lifecycle declaration."
        status = record(authority="distributor", claim="Distributor reports Discontinued.",
                        source_locator="https://distributor.example/ABC123")
        outcome = self.invoke(
            lambda _: SourceBatch([status]),
            missing_information=[declaration, "No change notice was read."],
            limitations=["Only one source was searched."],
            unresolved_questions=["Change notices were not read: no DigiKey login."])
        result = outcome["value"]
        self.assertEqual(result["missing_information"], [declaration, "No change notice was read."])
        self.assertEqual(result["limitations"][0], "Only one source was searched.")
        self.assertEqual(result["unresolved_questions"], ["Change notices were not read: no DigiKey login."])

    def test_adapter_failure_is_partial_and_invalid_sources_fail_with_its_issue(self):
        def timeout(_):
            raise TimeoutError("secret=PRIVATE")

        outcome = self.invoke(timeout)
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual([i["code"] for i in outcome["issues"]], ["evidence_researcher_tool_timeout"])
        self.assertEqual(outcome["value"]["findings"], [])
        self.assertNotIn("PRIVATE", json.dumps(outcome))

        outcome = self.invoke(lambda _: SourceBatch([record(claim="x" * 801)], ["evidence_researcher_tool_failed"]))
        self.assertEqual(outcome["status"], "failed")
        self.assertIsNone(outcome["value"])
        self.assertEqual([i["code"] for i in outcome["issues"]],
                         ["evidence_researcher_tool_failed", "evidence_researcher_source_invalid"])

    def test_invalid_request_is_the_input_failure_without_a_search(self):
        searched = []
        outcome = ModelFreeRunner(searched.append).invoke(request(questions=["x"] * 5))
        self.assertEqual(outcome["status"], "failed")
        self.assertEqual([(i["kind"], i["code"]) for i in outcome["issues"]],
                         [("input", "evidence_research_request_invalid")])
        self.assertEqual(searched, [])

    def test_a_failed_model_call_is_a_timeout_or_a_transport_failure(self):
        cases = [(TimeoutError("secret=PRIVATE"), "evidence_researcher_timeout"),
                 (ModelClientError("model_timeout", "safe"), "evidence_researcher_timeout"),
                 (ModelClientError("model_unavailable", "safe"), "evidence_researcher_transport_failed"),
                 (RuntimeError("secret=PRIVATE"), "evidence_researcher_transport_failed"),
                 (ResearchFailure("evidence_researcher_output_invalid"), "evidence_researcher_output_invalid")]
        for error, code in cases:
            with self.subTest(error=error):
                def broken(state, questions, error=error):
                    raise error

                with self.assertRaises(ResearchFailure) as caught:
                    model_call(broken, {"title": "t"}, {"category": {}})
                self.assertEqual(caught.exception.code, code)
                self.assertNotIn("PRIVATE", str(caught.exception))
        self.assertEqual(model_call(lambda state, questions: {"asked": sorted(questions)}, {}, {"b": 1, "a": 2}),
                         {"asked": ["a", "b"]})


if __name__ == "__main__":
    unittest.main()
