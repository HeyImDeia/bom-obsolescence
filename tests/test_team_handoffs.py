"""Student 2 outputs checked against the shared types and the Students 3 and 5 input/output contracts."""
import copy
import tempfile
import unittest
from pathlib import Path

from bom_scaffold import contracts
from bom_scaffold.bom.ingestion import apply_identity_mismatches, declared_fields, ingest_bom, prepare_identity
from tests.support import CORPUS, RAW, accepted, build_workbook, by_line_id, issue_codes, make_line, maybe

try:
    import openpyxl
except ImportError:
    openpyxl = None


def shape_problems(obj, typed_dict, path):
    keys = set(obj)
    problems = []
    if typed_dict.__required_keys__ - keys:
        problems.append(f"{path} missing {sorted(typed_dict.__required_keys__ - keys)}")
    if keys - typed_dict.__required_keys__ - typed_dict.__optional_keys__:
        problems.append(f"{path} has unknown {sorted(keys - typed_dict.__required_keys__ - typed_dict.__optional_keys__)}")
    return problems


def outcome_problems(outcome, value_check, path):
    problems = shape_problems(outcome, contracts.Outcome, path)
    problems += [p for issue in outcome["issues"] for p in shape_problems(issue, contracts.Issue, f"{path}.issue")]
    for record in outcome["evidence"]:
        problems += shape_problems(record, contracts.Evidence, f"{path}.evidence")
        problems += shape_problems(record["subject"], contracts.PartIdentity, f"{path}.evidence.subject")
    if outcome["value"] is not None:
        problems += value_check(outcome["value"])
    return problems


def identity_value_problems(value):
    problems = shape_problems(value, contracts.IdentityResult, "IdentityResult")
    for identity in (value["observed"] + value["candidates"] + ([value["selected"]] if value["selected"] else [])
                     + value.get("approved_alternates", [])):
        problems += shape_problems(identity, contracts.PartIdentity, "PartIdentity")
    return problems


class ContractShapeTests(unittest.TestCase):
    def sources(self):
        paths = [str(CORPUS)] + [str(p) for p in sorted(RAW.glob("*.csv"))]
        try:
            import python_calamine  # noqa: F401
            paths += [str(p) for p in sorted(RAW.glob("board.*"))]
        except ImportError:
            pass
        if openpyxl is not None:
            tmp = tempfile.TemporaryDirectory()
            self.addCleanup(tmp.cleanup)
            workbook = Path(tmp.name) / "board.xlsx"
            build_workbook(workbook)
            paths.append(str(workbook))
        return paths

    def test_every_output_matches_contracts_py(self):
        for path in self.sources():
            with self.subTest(source=Path(path).name):
                outcome = ingest_bom(path)
                problems = outcome_problems(outcome, lambda lines: [
                    p for line in lines for p in shape_problems(line, contracts.BomLine, "BomLine")
                    + [q for role in line["column_roles"] if role for q in shape_problems(role, contracts.ColumnRole, "ColumnRole")]
                ], "ingest_bom")
                for line in outcome["value"]:
                    problems += outcome_problems(prepare_identity(line, []), identity_value_problems, "prepare_identity")
                self.assertEqual(sorted(set(problems)), [])


class LifecycleHandoffTests(unittest.TestCase):
    """Student 3: lookup_lifecycle(subject) is called for every part Student 2 has resolved."""

    def test_resolved_identities_are_lookup_subjects(self):
        lines = ingest_bom(str(CORPUS))["value"]
        subjects = [o["value"]["selected"] for o in (prepare_identity(line, []) for line in lines)
                    if o["value"]["state"] == "resolved"]
        self.assertEqual(len(subjects), 168)
        for subject in subjects:
            self.assertEqual(set(subject), {"kind", "value", "namespace"})
            self.assertEqual(subject["kind"], "mpn")
            self.assertTrue(subject["value"] and subject["namespace"])


class DeclaredFieldsTests(unittest.TestCase):
    """Student 5: AssessmentContext fields come from the original line's declared package/voltage."""

    def test_corpus_line(self):
        fields = declared_fields(by_line_id(ingest_bom(str(CORPUS))["value"])["BOM00001"])
        self.assertEqual(fields["package"], "0402-CAP")
        self.assertEqual(fields["value"], "0u1")
        self.assertEqual(fields["description"], "CAP CER 0.1UF 16V Y5V 0402")
        self.assertEqual(fields["quantity"], "25")
        self.assertIsNone(fields["lifecycle_phase"])
        self.assertIsNone(fields["distributor"])

    def test_only_accepted_roles_and_raw_text(self):
        line = make_line(["Thing", "Value", "Package", "Notes"], ["LM358DR", " 100nF 50V ", "", "x"],
                         [maybe("part_identifier"), accepted("value"), accepted("package"), None])
        self.assertEqual(declared_fields(line), {"value": " 100nF 50V ", "package": None})

    def test_line_without_roles(self):
        self.assertEqual(declared_fields(make_line(["Value"], ["100nF"])), {})
        self.assertEqual(declared_fields("not a line"), {})


class IdentityMismatchTests(unittest.TestCase):
    """Student 3: identity_mismatches route back to Student 2 for original parts, never edited in place."""

    def resolved(self):
        line = make_line(["Part Number", "Manufacturer"], ["LM358DR", "Texas Instruments"],
                         [accepted("part_identifier"), accepted("manufacturer")])
        return prepare_identity(line, [])

    def test_resolved_identity_loses_its_selection_in_a_new_outcome(self):
        original = self.resolved()
        before = copy.deepcopy(original)
        updated = apply_identity_mismatches(original, ["Datasheet found is for LM358DT, not LM358DR"], "Evidence Researcher")
        self.assertEqual(original, before)
        result = updated["value"]
        self.assertEqual((updated["status"], result["state"], result["selected"]), ("complete", "ambiguous", None))
        self.assertEqual(result["candidates"], before["value"]["candidates"])
        self.assertIn("Selection withdrawn", result["explanation"])
        issue = updated["issues"][-1]
        self.assertEqual((issue["kind"], issue["code"], issue["scope"]),
                         ("uncertainty", "identity_mismatch_reported", "apply_identity_mismatches:line test.csv#2"))
        self.assertIn("LM358DT", issue["message"])

    def test_repeats_and_empty_lists_add_nothing(self):
        once = apply_identity_mismatches(self.resolved(), ["Other part"], "Evidence Researcher")
        twice = apply_identity_mismatches(once, ["Other part"], "Evidence Researcher")
        self.assertEqual(twice, once)
        self.assertEqual(apply_identity_mismatches(self.resolved(), [], "Evidence Researcher"), self.resolved())

    def test_other_states_are_kept(self):
        ambiguous = prepare_identity(make_line(["Part Number"], ["LM358DR"], [accepted("part_identifier")]), [])
        updated = apply_identity_mismatches(ambiguous, ["Other part"], "Evidence Researcher")
        self.assertEqual(updated["value"]["state"], "ambiguous")
        self.assertIn("state is unchanged", updated["value"]["explanation"])
        self.assertEqual(updated["issues"][-1]["source_location"], "test.csv row 2")

    def test_bad_input(self):
        malformed = apply_identity_mismatches(self.resolved(), ["ok", "", 3], "Evidence Researcher")
        self.assertEqual(issue_codes(malformed).count("identity_mismatch_malformed"), 2)
        self.assertEqual(malformed["value"]["state"], "ambiguous")
        self.assertIn("identity_mismatch_malformed", issue_codes(apply_identity_mismatches(self.resolved(), "text", "Student 3")))
        failed = apply_identity_mismatches({"status": "complete"}, ["x"], "Student 3")
        self.assertEqual((failed["status"], failed["value"], issue_codes(failed)), ("failed", None, ["malformed_identity_outcome"]))
        no_value = {"status": "failed", "value": None, "issues": [], "evidence": []}
        self.assertEqual(issue_codes(apply_identity_mismatches(no_value, ["x"], "Student 3")), ["identity_mismatch_reported"])


if __name__ == "__main__":
    unittest.main()
