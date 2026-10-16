"""The Nimble runner through the researcher hook: a fake decision model, DigiKey from recorded fixtures."""
from copy import deepcopy
import json
import unittest

from bom_scaffold.clients.digikey import DigiKeyError, DigiKeyNoRecord
from bom_scaffold.clients.model_client import ModelClientError
from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.lifecycle.evidence_records import SourceBatch
from bom_scaffold.lifecycle.nimble_researcher import NimbleResearcher
from bom_scaffold.lifecycle.pcn_classifier import NIMBLE_TECHNICAL_FACTS
from bom_scaffold.lifecycle.pcn_documents import NoticeUnreadable, PdfReaderMissing
from bom_scaffold.lifecycle.sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources

from .test_lifecycle import DuplicateClient
from .test_pcn_classifier import DESIGN_QUOTE, DIE_QUOTE, no_facts, picks, status_record
from .test_pcn_documents import NOW, PCN_DIR, PcnClient, ne555p_product, pcn_list


FACTS = list(NIMBLE_TECHNICAL_FACTS)

SUBJECT = {"kind": "mpn", "value": "NE555P", "namespace": "Texas Instruments"}
QUESTIONS = ["What lifecycle status does DigiKey report for this exact part?",
             "Is there an explicit manufacturer lifecycle declaration?",
             "Has the manufacturer announced a change or discontinuance affecting this part?"]
STATUS_UNKNOWN = "DigiKey's lifecycle status for this exact part is not known. "
NO_RECORDS = "The approved search returned no usable exact-subject source records."
OTHER_PART = "DigiKey's record names a different part or manufacturer than requested."
NOTICES_UNKNOWN = "Whether the manufacturer has announced a change or discontinuance is not known. "
NO_DECLARATION = "This search did not obtain an explicit manufacturer lifecycle declaration."
NE555P_ANSWERS = {
    "NE555 Timers Design Change": ("design_or_part_change", DESIGN_QUOTE),
    "Qualification of RFAB": ("design_or_part_change", DIE_QUOTE),
    "Qualification of new Mold Compound": (
        "routine_change", "Reason for Change: Current mold compound material is no longer available"),
    "Qualification of an improved material set": (
        "routine_change", "Reason for Change: Continuity of Supply"),
}


class TitledDecisions:
    """A fake decision model: answers by the start of the notice title; records every call.

    `outage=(n, error)` raises `error` on call number `n` (from 0). The supply question is
    answered `ends_supply`.
    """
    def __init__(self, answers, outage=None, ends_supply=0.0):
        self.answers = answers
        self.outage = outage
        self.ends_supply = ends_supply
        self.calls = []

    def __call__(self, state, questions):
        self.calls.append((deepcopy(state), deepcopy(questions)))
        if self.outage and self.outage[0] == len(self.calls) - 1:
            raise self.outage[1]
        category, quote = next(answer for title, answer in self.answers.items() if state["title"].startswith(title))
        if "category" in questions:
            return picks(category=category)
        if "die_design_change" in questions:
            return no_facts()
        if "ends_supply" in questions:
            return {"ends_supply": {"type": "noul", "noul": self.ends_supply}}
        return picks(**{name: next((key for key, sentence in question["criteria"].items() if sentence == quote), "none")
                        for name, question in questions.items()})


def fixture_document(url):
    fixture = PCN_DIR / (url.rsplit("/", 1)[1][:-4] + ".txt")
    if not fixture.exists():
        raise NoticeUnreadable("download failed with HTTP 404")
    return fixture.read_text(encoding="utf-8")


class NimbleResearcherTests(unittest.TestCase):
    def tearDown(self):
        configure_evidence_researcher(None)

    def research(self, pcns, model, *, details=None, error=None, subject=SUBJECT, can_fetch_pcns=True,
                 reader=fixture_document):
        client = PcnClient(details=details or ne555p_product(), pcns=pcns, error=error, can_fetch_pcns=can_fetch_pcns)
        return self.install(model, DigiKeyLifecycleSources(client, clock=lambda: NOW, read_document=reader), subject)

    def install(self, model, search, subject=SUBJECT, **changes):
        self.model = model
        self.searched = []

        def source(identity):
            self.searched.append(identity)
            return search(identity)

        counter = iter(range(20))
        configure_evidence_researcher(NimbleResearcher(
            model, source, DIGIKEY_SOURCE_HOSTS, evidence_id_factory=lambda: f"ev_{next(counter)}"))
        return invoke_evidence_researcher({
            "subject": subject, "lookup": {"status": "complete", "value": [], "issues": [], "evidence": []},
            "known_evidence": [], "questions": QUESTIONS, **changes})

    def test_ne555p_end_to_end_with_facts_asked_only_for_routine_notices(self):
        outcome = self.research(pcn_list("NE555P_pcns.json"), TitledDecisions(NE555P_ANSWERS))
        self.assertEqual((outcome["status"], outcome["issues"]), ("complete", []))
        self.assertEqual(self.searched, [SUBJECT])
        result = outcome["value"]
        self.assertEqual(outcome["evidence"], result["findings"])
        self.assertEqual([f["evidence_id"] for f in result["findings"]], ["ev_0", "ev_1", "ev_2", "ev_3"])
        self.assertEqual(result["findings"][0]["claim"], "DigiKey reports ProductStatus='Active'.")
        self.assertEqual(result["findings"][2], {
            "evidence_id": "ev_2", "subject": SUBJECT,
            "claim": "Texas Instruments PCN 20260326003.1 (PCN date 2026-03-27): design_or_part_change. "
                     f'Quote: "{DESIGN_QUOTE}"',
            "source_locator": "https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/8924/PCN20260326003.1.pdf",
            "publisher": "Texas Instruments", "retrieved_at": NOW, "published_on": "2026-03-27",
            "effective_on": "2026-06-25", "limitations": ["Manufacturer notice retrieved from DigiKey's document host."]})
        self.assertEqual(result["pcn_classifications"], [
            {"evidence_id": "ev_2", "category": "design_or_part_change", "quote": DESIGN_QUOTE},
            {"evidence_id": "ev_3", "category": "design_or_part_change", "quote": DIE_QUOTE}])
        # All three questions are answered or covered by the one fixed line.
        self.assertEqual(result["unresolved_questions"], [])
        self.assertEqual(result["missing_information"], [NO_DECLARATION])
        self.assertEqual(result["conflicts"], [])
        self.assertEqual(result["identity_mismatches"], [])
        self.assertEqual(result["limitations"], [
            "This adapter searches DigiKey ProductDetails and DigiKey-listed change notices only.",
            "2 routine change notice(s) were classified and not reported as evidence: 20210114000.1, 20170310000.",
            "DigiKey is a distributor; its product status is not a manufacturer lifecycle declaration.",
            "Manufacturer publication and effective dates are not provided by this record.",
            "Stock changes over time and does not establish lifecycle status.",
            "Manufacturer notice retrieved from DigiKey's document host.",
            "Distributor status is distributor-scoped, not a manufacturer lifecycle declaration.",
            "Stock and orderability describe availability, not lifecycle status."])
        # No tool request and no analysis: a category and a quote question per notice, and the
        # technical facts in between for the two routine ones.
        self.assertEqual([list(questions) for _, questions in self.model.calls],
                         [["category"], ["quote_0"]] * 2 + [["category"], FACTS, ["quote_0"]] * 2)
        self.assertEqual([sorted(state) for state, _ in self.model.calls], [["text", "title"]] * 10)
        asked = json.dumps(self.model.calls)
        self.assertNotIn("PCN Design/Specification", asked)
        self.assertNotIn("mm.digikey.com", asked)

    def test_a_decision_model_outage_fails_the_research_and_degrades_no_notice(self):
        cases = [(TimeoutError("secret=PRIVATE"), "evidence_researcher_timeout", "The model request timed out."),
                 (ModelClientError("model_timeout", "safe"), "evidence_researcher_timeout",
                  "The model request timed out."),
                 (ModelClientError("model_unavailable", "safe"), "evidence_researcher_transport_failed",
                  "The model endpoint did not return a usable response."),
                 (ConnectionError("secret=PRIVATE"), "evidence_researcher_transport_failed",
                  "The model endpoint did not return a usable response.")]
        for error, code, message in cases:
            # The first category question; after two design notices, the first routine notice's
            # technical facts; and the quote question after them.
            for call in (0, 5, 6):
                with self.subTest(error=error, call=call):
                    outcome = self.research(pcn_list("NE555P_pcns.json"),
                                            TitledDecisions(NE555P_ANSWERS, outage=(call, error)))
                    self.assertEqual((outcome["status"], outcome["value"], outcome["evidence"]), ("failed", None, []))
                    self.assertEqual(outcome["issues"], [{
                        "kind": "operational", "code": code, "message": message,
                        "scope": "invoke_evidence_researcher"}])
                    self.assertEqual(len(self.model.calls), call + 1)
                    self.assertNotIn("PRIVATE", json.dumps(outcome))

    def test_question_3_is_unresolved_with_the_reason_when_no_notice_was_read(self):
        def unreadable(url):
            raise NoticeUnreadable("download timed out")

        def no_reader(url):
            raise PdfReaderMissing()

        listed = pcn_list("NE555P_pcns.json")
        cases = [
            ("no login", {"pcns": listed, "can_fetch_pcns": False}, "complete",
             "PCNs were not searched: no DigiKey user login is configured."),
            ("login expired", {"pcns": DigiKeyError("digikey_pcn_login_expired", "PRIVATE")}, "complete",
             "PCNs were not searched: the DigiKey user login is missing or expired."),
            ("unreadable", {"pcns": listed, "reader": unreadable}, "partial",
             "Change notices not read: NE555 Timers Design Change 27/Mar/2026 (download timed out); "
             "Mult Dev Datasheet 12/Feb/2025 (download timed out); Mold Compound 24/Feb/2021 (download timed out); "
             "Material Set 30/Mar/2017 (download timed out)."),
            ("no pdf reader", {"pcns": listed, "reader": no_reader}, "complete",
             "PCN documents were not read: the PDF reader (pypdf) is not installed."),
            ("list not retrieved", {"pcns": DigiKeyError("digikey_unavailable", "PRIVATE")}, "partial",
             "DigiKey's change-notice list could not be retrieved."),
            ("none listed", {"pcns": DigiKeyNoRecord("digikey_no_record", "PRIVATE")}, "complete",
             "DigiKey lists no change notices for this product."),
            ("empty list", {"pcns": {"DigiKeyPartNumber": "296-NE555P-ND", "ProductChangeNotifications": []}},
             "complete", "The source search returned no change notices."),
        ]
        for name, setup, status, reason in cases:
            with self.subTest(name):
                outcome = self.research(setup.pop("pcns"), TitledDecisions({}), **setup)
                self.assertEqual(outcome["status"], status)
                result = outcome["value"]
                self.assertEqual(result["unresolved_questions"], [NOTICES_UNKNOWN + reason])
                self.assertEqual(result["missing_information"], [NO_DECLARATION])
                self.assertEqual(result["pcn_classifications"], [])
                self.assertEqual(self.model.calls, [])
                self.assertNotIn("PRIVATE", json.dumps(outcome))

    def test_question_1_is_unresolved_with_the_reason_when_digikey_gives_no_status(self):
        outcome = self.research(pcn_list("NE555P_pcns.json"), TitledDecisions(NE555P_ANSWERS),
                                details=ne555p_product(ProductStatus=None))
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["value"]["unresolved_questions"],
                         [STATUS_UNKNOWN + "The returned DigiKey record has no product status."])
        self.assertEqual(outcome["value"]["missing_information"], [NO_DECLARATION])
        self.assertEqual(len(outcome["value"]["pcn_classifications"]), 2)

    def test_question_1_names_the_adapter_reason_for_an_unusable_identity(self):
        lm358 = {"kind": "mpn", "value": "LM358DR", "namespace": "Analog Devices"}
        outcome = self.install(TitledDecisions({}), DigiKeyLifecycleSources(DuplicateClient(), clock=lambda: NOW), lm358)
        self.assertEqual(outcome["value"]["unresolved_questions"], [
            STATUS_UNKNOWN + "DigiKey lists this part number under several manufacturers "
                             "(Rohm Semiconductor, Texas Instruments); none matches the namespace.",
            NOTICES_UNKNOWN + "The source search returned no change notices."])
        distributor = {"kind": "distributor", "value": "296-NE555P-ND", "namespace": "DigiKey"}
        outcome = self.research(pcn_list("NE555P_pcns.json"), TitledDecisions({}), subject=distributor)
        self.assertEqual(outcome["value"]["unresolved_questions"], [
            STATUS_UNKNOWN + "This source adapter supports MPN identities only.",
            NOTICES_UNKNOWN + "The source search returned no change notices."])

    def test_a_silent_adapter_still_leaves_both_questions_open(self):
        outcome = self.install(TitledDecisions({}), lambda _: SourceBatch())
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["value"]["unresolved_questions"], [
            STATUS_UNKNOWN + "The source search returned no DigiKey status record.",
            NOTICES_UNKNOWN + "The source search returned no change notices."])

    def test_no_product_record_leaves_two_reasoned_questions_and_no_other(self):
        outcome = self.research(pcn_list("NE555P_pcns.json"), TitledDecisions({}),
                                error=DigiKeyNoRecord("digikey_no_record", "PRIVATE"))
        self.assertEqual((outcome["status"], outcome["evidence"]), ("complete", []))
        self.assertEqual(outcome["value"]["unresolved_questions"], [
            STATUS_UNKNOWN + "DigiKey returned no product record.",
            NOTICES_UNKNOWN + "The source search returned no change notices."])
        self.assertEqual(outcome["value"]["missing_information"], [NO_RECORDS, NO_DECLARATION])
        self.assertEqual(self.model.calls, [])

    def test_a_record_for_another_manufacturer_answers_neither_question(self):
        outcome = self.research(pcn_list("NE555P_pcns.json"), TitledDecisions(NE555P_ANSWERS),
                                details=ne555p_product(Manufacturer={"Name": "Rohm Semiconductor"}))
        self.assertEqual((outcome["status"], outcome["evidence"]), ("complete", []))
        result = outcome["value"]
        self.assertEqual(result["unresolved_questions"], [STATUS_UNKNOWN + OTHER_PART, NOTICES_UNKNOWN + OTHER_PART])
        self.assertEqual(result["pcn_classifications"], [])
        self.assertEqual(len(result["identity_mismatches"]), 4)  # Status, stock and two reported notices.
        self.assertIn("Rohm Semiconductor", result["identity_mismatches"][0])

    def test_adapter_failure_is_a_partial_result(self):
        for error, code, message in [
                (DigiKeyError("digikey_rate_limited", "PRIVATE"), "evidence_researcher_tool_failed",
                 "An approved source lookup failed; source coverage is incomplete."),
                (TimeoutError("secret=PRIVATE"), "evidence_researcher_tool_timeout",
                 "An approved source lookup timed out; source coverage is incomplete.")]:
            with self.subTest(code=code):
                outcome = self.research(pcn_list("NE555P_pcns.json"), TitledDecisions({}), error=error)
                self.assertEqual(outcome["status"], "partial")
                self.assertEqual(outcome["issues"], [{"kind": "operational", "code": code, "message": message,
                                                      "scope": "invoke_evidence_researcher"}])
                self.assertEqual(outcome["value"]["findings"], [])
                self.assertEqual(outcome["value"]["unresolved_questions"],
                                 [STATUS_UNKNOWN + message, NOTICES_UNKNOWN + message])
                self.assertEqual(outcome["value"]["missing_information"], [NO_RECORDS, NO_DECLARATION])
                self.assertEqual(self.model.calls, [])
                self.assertNotIn("PRIVATE", json.dumps(outcome))

    def test_guard_conflict_is_reported_and_a_documentless_notice_needs_no_model(self):
        subject = {"kind": "mpn", "value": "LM3914N-1/NOPB", "namespace": "Texas Instruments"}
        details = ne555p_product(ManufacturerProductNumber="LM3914N-1/NOPB",
                                 ProductVariations=[{"DigiKeyProductNumber": "LM3914N-1/NOPB-ND"}])
        samples = "For samples of any replacement products, please contact your local sales representative."
        model = TitledDecisions({"Discontinuance of Select Dual Row": ("routine_change", samples)})
        outcome = self.research(pcn_list("LM3914N-1_NOPB_pcns.json"), model, details=details, subject=subject)
        # DigiKey lists a second end-of-life notice without a document: an adapter failure.
        self.assertEqual(outcome["status"], "partial")
        self.assertEqual([i["code"] for i in outcome["issues"]], ["evidence_researcher_tool_failed"])
        result = outcome["value"]
        self.assertEqual(result["pcn_classifications"], [
            {"evidence_id": "ev_2", "category": "unclear", "quote": samples, "reason": "eol_signal"},
            {"evidence_id": "ev_3", "category": "end_of_life", "quote": None}])
        [conflict] = result["conflicts"]
        self.assertTrue(conflict.startswith(
            "ev_2: 20171214001: Python end-of-life signal (DigiKey PcnType 'PCN Obsolescence/EOL' and notice text"))
        self.assertTrue(conflict.endswith("conflicts with the model's routine_change; recorded as unclear."))
        self.assertEqual(result["unresolved_questions"], [])
        self.assertEqual(result["missing_information"], [NO_DECLARATION])
        # Only the notice with a document was put to the model.
        self.assertEqual([(state["title"], list(questions)) for state, questions in self.model.calls], [
            ("Discontinuance of Select Dual Row Leadframe Devices", ["category"]),
            ("Discontinuance of Select Dual Row Leadframe Devices", FACTS),
            ("Discontinuance of Select Dual Row Leadframe Devices", ["ends_supply"]),
            ("Discontinuance of Select Dual Row Leadframe Devices", ["quote_0"])])

    def test_only_a_documentless_end_of_life_notice_makes_no_model_call_and_leaves_question_3_open(self):
        def unreadable(url):
            raise NoticeUnreadable("download timed out")

        subject = {"kind": "mpn", "value": "LM3914N-1/NOPB", "namespace": "Texas Instruments"}
        details = ne555p_product(ManufacturerProductNumber="LM3914N-1/NOPB",
                                 ProductVariations=[{"DigiKeyProductNumber": "LM3914N-1/NOPB-ND"}])
        outcome = self.research(pcn_list("LM3914N-1_NOPB_pcns.json"), TitledDecisions({}), details=details,
                                subject=subject, reader=unreadable)
        self.assertEqual(outcome["status"], "partial")
        result = outcome["value"]
        self.assertEqual(result["pcn_classifications"], [{"evidence_id": "ev_2", "category": "end_of_life", "quote": None}])
        self.assertEqual(result["findings"][2]["claim"],
                         "DigiKey PCN without description (PCN date unknown): end_of_life per DigiKey PcnType "
                         "'PCN Obsolescence/EOL'; no notice document was available.")
        self.assertEqual(result["unresolved_questions"], [
            NOTICES_UNKNOWN + "Change notices not read: Mult Devices EOL 19/Dec/2017 (download timed out); "
                              "without description (no document link)."])
        self.assertEqual(self.model.calls, [])

    def test_differing_status_strings_are_a_conflict_built_in_python(self):
        other = {**status_record(), "record_id": "other_status", "claim": "A second listing reports Obsolete.",
                 "source_locator": "https://www.digikey.com/en/products/detail/texas-instruments/NE555P/000000",
                 "lifecycle_status": "Obsolete"}
        outcome = self.install(TitledDecisions({}), lambda _: SourceBatch([status_record(), other]))
        self.assertEqual(outcome["status"], "complete")
        self.assertEqual(outcome["value"]["conflicts"],
                         ["Source status disagreement: ev_0 reports Active; ev_1 reports Obsolete."])
        self.assertEqual(outcome["value"]["unresolved_questions"],
                         [NOTICES_UNKNOWN + "The source search returned no change notices."])
        self.assertEqual(self.model.calls, [])

    def test_invalid_request_is_the_existing_input_failure(self):
        model = TitledDecisions(NE555P_ANSWERS)
        outcome = self.install(model, lambda _: SourceBatch([status_record()]), questions=["x"] * 5)
        expected = {"status": "failed", "value": None, "evidence": [], "issues": [{
            "kind": "input", "code": "evidence_research_request_invalid",
            "message": "The research request is invalid or exceeds the supported budget.",
            "scope": "invoke_evidence_researcher"}]}
        self.assertEqual(outcome, expected)
        # Called directly, without the hook's own check, the runner answers the same.
        searched = []
        runner = NimbleResearcher(model, searched.append, DIGIKEY_SOURCE_HOSTS)
        self.assertEqual(runner.invoke({"subject": SUBJECT, "questions": QUESTIONS}), expected)
        self.assertEqual((self.searched, searched, model.calls), ([], [], []))


if __name__ == "__main__":
    unittest.main()
