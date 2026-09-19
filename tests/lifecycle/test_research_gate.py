import unittest

from bom_scaffold.lifecycle.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.lifecycle.service import (
    assess_lifecycle, configure_evidence_researcher, needs_research, research_if_needed,
)

from .test_assess_lifecycle import lookup
from .test_lifecycle import NOW, FakeClient, mpn, product


class RecordingRunner:
    def __init__(self):
        self.requests = []

    def invoke(self, request):
        self.requests.append(request)
        return {"status": "complete", "value": None, "issues": [], "evidence": []}


class NeedsResearchTests(unittest.TestCase):
    def test_clean_active_part_needs_no_research(self):
        self.assertEqual(needs_research(lookup("Active")), [])

    def test_any_other_status_needs_research(self):
        for status in ("Obsolete", "Not For New Designs", "Last Time Buy", "Preliminary",
                       "Discontinued at Digi-Key", "Something New"):
            with self.subTest(status=status):
                self.assertTrue(needs_research(lookup(status)))

    def test_status_word_is_matched_ignoring_case(self):
        self.assertEqual(needs_research(lookup("active")), [])

    def test_no_record_needs_research(self):
        result = lookup(error=DigiKeyNoRecord("digikey_no_record", "none"))
        self.assertTrue(needs_research(result))

    def test_failed_lookup_needs_research(self):
        result = lookup(error=DigiKeyError("digikey_timeout", "timed out"))
        self.assertTrue(needs_research(result))

    def test_unchecked_change_notices_need_research(self):
        # No DigiKey user login: PCNs were never looked at, so Active is not yet clean.
        result = lookup(details=product(), can_fetch_pcns=False)
        self.assertTrue(needs_research(result))

    def test_listed_change_notices_need_research(self):
        pcns = {
            "DigiKeyPartNumber": "ABC123-ND",
            "ProductChangeNotifications": [{
                "PcnType": "Product Discontinuation", "PcnDescription": "Last order 2027-01-01",
                "PcnLink": "https://mm.digikey.com/x.pdf", "PcnDate": "2026-01-01",
            }],
        }
        self.assertTrue(needs_research(lookup(details=product(), pcns=pcns)))

    def test_active_with_end_of_life_or_discontinued_flag_needs_research(self):
        for flag in ("EndOfLife", "Discontinued"):
            with self.subTest(flag=flag):
                self.assertTrue(needs_research(lookup(details=product(**{flag: True}))))

    def test_active_with_last_buy_date_needs_research(self):
        result = lookup(details=product(DateLastBuyChance="2027-03-01T00:00:00"))
        self.assertTrue(needs_research(result))

    def test_questions_are_the_ones_the_researcher_is_asked(self):
        questions = needs_research(lookup("Obsolete"))
        self.assertEqual(len(questions), len(set(questions)))
        self.assertTrue(all(isinstance(q, str) and q for q in questions))


class ResearchIfNeededTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_clean_active_part_skips_the_model(self):
        runner = RecordingRunner()
        configure_evidence_researcher(runner)
        result = research_if_needed(mpn(), lookup("Active"))
        self.assertEqual(runner.requests, [])
        self.assertEqual(result["status"], "not_attempted")
        self.assertIsNone(result["value"])
        self.assertEqual([i["code"] for i in result["issues"]], ["research_not_needed"])

    def test_hard_case_reaches_the_researcher_with_the_lookup(self):
        runner = RecordingRunner()
        configure_evidence_researcher(runner)
        outcome = lookup("Obsolete")
        result = research_if_needed(mpn(), outcome)
        self.assertEqual(len(runner.requests), 1)
        request = runner.requests[0]
        self.assertEqual(request["subject"], mpn())
        self.assertEqual(request["lookup"], outcome)
        self.assertEqual(request["known_evidence"], outcome["evidence"])
        self.assertEqual(request["questions"], needs_research(outcome))
        self.assertEqual(result["status"], "complete")


class AssessSkippedResearchTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def test_complete_lookup_with_skipped_research_is_complete(self):
        outcome = lookup("Active")
        result = assess_lifecycle(mpn(), outcome, research_if_needed(mpn(), outcome))
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["value"]["lifecycle_label"], "ACTIVE")
        self.assertEqual([i["code"] for i in result["issues"]], ["research_not_needed"])

    def test_partial_lookup_with_skipped_research_stays_partial(self):
        outcome = lookup(details=product(), can_fetch_pcns=False)
        skipped = {"status": "not_attempted", "value": None, "issues": [], "evidence": []}
        result = assess_lifecycle(mpn(), outcome, skipped)
        self.assertEqual(result["status"], "partial")


class LightCheckGateTests(unittest.TestCase):
    """A light check never reaches the model: unchecked notices are not a question."""

    def tearDown(self):
        configure_evidence_researcher(None)

    def test_light_check_asks_no_questions(self):
        self.assertEqual(needs_research(lookup(include_notices=False)), [])

    def test_light_check_asks_no_questions_whatever_the_status(self):
        for status in ("Obsolete", "Not For New Designs", "Discontinued at Digi-Key",
                       "Something New"):
            with self.subTest(status=status):
                self.assertEqual(needs_research(lookup(status, include_notices=False)), [])

    def test_a_failed_light_check_still_needs_research(self):
        # Nothing was skipped: the lookup never got as far as the notices.
        result = lookup(error=DigiKeyError("digikey_timeout", "timed out"), include_notices=False)
        self.assertTrue(needs_research(result))

    def test_light_check_skips_the_model_under_its_own_code(self):
        runner = RecordingRunner()
        configure_evidence_researcher(runner)
        result = research_if_needed(mpn(), lookup("Obsolete", include_notices=False))
        self.assertEqual(runner.requests, [])
        self.assertEqual(result["status"], "not_attempted")
        self.assertEqual([i["code"] for i in result["issues"]], ["research_light_check"])
        self.assertIn("change notices not checked", result["issues"][0]["message"])

    def test_full_check_of_the_same_part_still_reaches_the_model(self):
        runner = RecordingRunner()
        configure_evidence_researcher(runner)
        research_if_needed(mpn(), lookup("Obsolete"))
        self.assertEqual(len(runner.requests), 1)


if __name__ == "__main__":
    unittest.main()
