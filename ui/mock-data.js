/* Synthetic demo data shaped like RunResult (bom_scaffold/contracts.py).
   Every part number, publisher and source below is invented for this prototype.
   Replace window.MOCK_RUN with the real RunResult when the coordinator is connected. */
(function () {
  var RETRIEVED = "2026-09-18";
  var HEAD = ["Ref", "Qty", "Part number", "Description", "Package"];
  var CONTEXT = {
    scope: "Direct replacement",
    requirements: ["package", "supply_voltage_range", "temperature_range"],
    source_notes: "Sample BOM for the prototype."
  };

  function pid(value) { return { kind: "mpn", value: value, namespace: "mock-vendor" }; }
  function out(status, value, issues, evidence) {
    return { status: status, value: value === undefined ? null : value, issues: issues || [], evidence: evidence || [] };
  }
  function issue(kind, code, message, scope, loc) {
    var i = { kind: kind, code: code, message: message, scope: scope };
    if (loc) i.source_location = loc;
    return i;
  }
  function ev(id, part, claim, locator, publisher, published, effective, limits) {
    return {
      evidence_id: id, subject: pid(part), claim: claim, source_locator: locator, publisher: publisher,
      retrieved_at: RETRIEVED, published_on: published || null, effective_on: effective || null, limitations: limits || []
    };
  }
  function identity(line, state, selected, observed, candidates, explanation) {
    return out(state === "unsupported" ? "unsupported" : "complete", {
      line_id: line, observed: observed.map(pid), candidates: candidates.map(pid),
      selected: selected ? pid(selected) : null, state: state, explanation: explanation, evidence_ids: []
    });
  }
  // risk_level is required on LifecycleResult: "Low" | "Medium" | "High" | "Unknown".
  // Python decides it in assess_lifecycle; the UI only displays it, so each
  // fixture states its own level rather than deriving one from the summary text.
  // Optional ai: { ids, pcn } fills ai_evidence_ids (records the Evidence
  // Researcher found) and pcn_classifications (its change-notice categories).
  function lifecycle(part, state, label, level, risk, explanation, ids, evidence, status, ai) {
    var value = {
      subject: pid(part), state: state, lifecycle_label: label,
      risk_level: level, risk_summary: risk, explanation: explanation, evidence_ids: ids
    };
    if (ai) { value.ai_evidence_ids = ai.ids; value.pcn_classifications = ai.pcn || []; }
    return out(status || "complete", value, [], evidence);
  }
  function line(n, row, cells) {
    return {
      line_id: "L" + (n < 10 ? "0" : "") + n, source_file: "sample-bom.csv",
      source_location: "row " + (row), raw_cells: cells, headers: HEAD
    };
  }
  function cand(id, original, proposed, reason, specs) {
    return { candidate_id: id, original: pid(original), proposed: pid(proposed), reason: reason, specifications: specs, evidence_ids: specs.map(function (s) { return s.evidence_id; }) };
  }
  function assess(id, tech, avail, passed, failed, unknown, explanation, missing, limits, lc) {
    return out("complete", {
      candidate_id: id, technical_status: tech, availability_status: avail, checks_passed: passed, checks_failed: failed,
      checks_unknown: unknown, explanation: explanation, missing_information: missing, limitations: limits, evidence_ids: [], lifecycle: lc
    });
  }
  var notApproval = "This is not engineering approval.";
  var activeLc = function (p) { return lifecycle(p, "known", "Active", "Low", "No lifecycle risk found.", "The manufacturer product page lists the part as in production.", [], []); };

  /* L01 */
  var e01 = ev("E-L01-1", "EP-R0603-10K1", "Listed as in production.", "example.invalid/mock-vendor/EP-R0603-10K1", "Mock Vendor product page", null, null, []);
  var p1 = {
    line: line(1, 2, ["R12", "4", "EP-R0603-10K1", "RES 10k 1% 0603", "0603"]),
    identity: identity("L01", "resolved", "EP-R0603-10K1", ["EP-R0603-10K1"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("EP-R0603-10K1", "known", "Active", "Low", "No lifecycle risk found.", "The manufacturer product page lists the part as in production.", ["E-L01-1"], [e01]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: [e01]
  };

  /* L02 */
  var e02a = ev("E-L02-1", "XS-1042A", "Manufacturer advises a newer part for new designs. No end-of-life date is published.", "example.invalid/mock-vendor/XS-1042A/notice", "Mock Vendor product notice", "2026-04-02", null, ["No end-of-life date is given, so the remaining supply time is unknown."]);
  var e02b = ev("E-L02-2", "XS-1042A", "Listed by one distributor with stock. No last-time-buy announcement found.", "example.invalid/mock-distributor-a/XS-1042A", "Mock Distributor A", null, null, ["A distributor listing shows stock, not a lifecycle decision."]);
  var s02 = ev("E-L02-3", "XS-1042B", "Datasheet: package LQFP48, supply 1.8 to 3.6 V, core clock up to 80 MHz.", "example.invalid/mock-vendor/XS-1042B/datasheet", "Mock Vendor datasheet", "2026-02-11", null, []);
  var s02b = ev("E-L02-4", "XS-1080C", "Datasheet: package LQFP48, supply 1.8 to 3.6 V.", "example.invalid/mock-vendor/XS-1080C/datasheet", "Mock Vendor datasheet", "2025-11-20", null, ["The datasheet excerpt does not list flash size or temperature grade."]);
  var c02a = cand("C-L02-1", "XS-1042A", "XS-1042B", "Newer revision of the same family. Same package and supply range per the datasheet.", [s02]);
  var c02b = cand("C-L02-2", "XS-1042A", "XS-1080C", "Larger family member with the same package.", [s02b]);
  var p2 = {
    line: line(2, 3, ["U3", "1", "XS-1042A", "MCU 32-bit 64 MHz LQFP48", "LQFP48"]),
    identity: identity("L02", "resolved", "XS-1042A", ["XS-1042A"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("XS-1042A", "known", "Not recommended for new designs", "Medium", "Medium: still orderable, but the manufacturer points to a newer part and gives no end-of-life date.", "The manufacturer notice and one distributor listing agree the part is still available. Neither states how long it will stay so.", ["E-L02-1", "E-L02-2"], [e02a, e02b]),
    context: CONTEXT,
    candidates: out("complete", [c02a, c02b], [], [s02, s02b]),
    assessments: {
      "C-L02-1": assess("C-L02-1", "compatible", "available",
        ["Package matches: LQFP48", "Supply range covers 1.8 to 3.6 V", "Core clock is at least 64 MHz"], [], [],
        "All listed checks pass on the retrieved datasheet data. " + notApproval, [],
        ["The checks cover the listed requirements only, not board-level validation."], activeLc("XS-1042B")),
      "C-L02-2": assess("C-L02-2", "undetermined", "unknown",
        ["Package matches: LQFP48", "Supply range covers 1.8 to 3.6 V"], [], ["Temperature grade not found in the sources"],
        "Two checks pass. One requirement could not be checked because the data is missing. Missing data is not a confirmed mismatch.",
        ["Operating temperature grade", "Flash size"], ["Availability was not found in any retrieved source."],
        lifecycle("XS-1080C", "unknown", null, "Unknown", "Unknown: no lifecycle statement found.", "No retrieved source states a lifecycle status.", [], []))
    },
    evidence: [e02a, e02b, s02, s02b]
  };

  /* L03 */
  var p3 = {
    line: line(3, 4, ["U7", "2", "LDO-33-EX / LDO-33-EXA", "LDO 3.3 V 500 mA", "SOT-223"]),
    identity: identity("L03", "ambiguous", null, ["LDO-33-EX / LDO-33-EXA"], ["LDO-33-EX", "LDO-33-EXA"],
      "The cell holds two part numbers separated by a slash. The tool did not pick one."),
    lifecycle: out("not_attempted", null, [issue("uncertainty", "identity_ambiguous", "Lifecycle lookup waits for a single resolved part number.", "L03")]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: []
  };

  /* L04 */
  var e04a = ev("E-L04-1", "EP-C0805-106K16", "Listed as active with stock.", "example.invalid/mock-distributor-b/EP-C0805-106K16", "Mock Distributor B", null, null, ["The listing has no date."]);
  var e04b = ev("E-L04-2", "EP-C0805-106K16", "Discontinuation notice: last orders accepted until 2026-06-30.", "example.invalid/mock-vendor/pcn/2026-014", "Mock Vendor change notice", "2026-01-15", "2026-06-30", []);
  var s04a = ev("E-L04-3", "EP-C0805-106K25", "Datasheet: 10 uF, 25 V, dielectric Y5V, 0805.", "example.invalid/mock-vendor/EP-C0805-106K25/datasheet", "Mock Vendor datasheet", "2025-09-03", null, []);
  var s04b = ev("E-L04-4", "EP-C0805-106M16", "Datasheet: 10 uF, 16 V, dielectric X5R, 0805, tolerance not stated in the retrieved page.", "example.invalid/mock-vendor/EP-C0805-106M16/datasheet", "Mock Vendor datasheet", "2025-10-08", null, ["Tolerance is missing from the retrieved page."]);
  var c04a = cand("C-L04-1", "EP-C0805-106K16", "EP-C0805-106K25", "Higher voltage rating in the same package.", [s04a]);
  var c04b = cand("C-L04-2", "EP-C0805-106K16", "EP-C0805-106M16", "Same rating from the same family, different tolerance code.", [s04b]);
  var p4 = {
    line: line(4, 5, ["C21", "6", "EP-C0805-106K16", "CAP 10 uF 16 V X5R 0805", "0805"]),
    identity: identity("L04", "resolved", "EP-C0805-106K16", ["EP-C0805-106K16"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("EP-C0805-106K16", "conflicting", null, "Unknown", "Unclear: two sources disagree.",
      "A distributor lists the part as active. The manufacturer change notice says it is discontinued. The disagreement is not resolved.", ["E-L04-1", "E-L04-2"], [e04a, e04b], null,
      { ids: ["E-L04-2"], pcn: [{ evidence_id: "E-L04-2", category: "unclear", quote: null, reason: "quote_unverified" }] }),
    context: CONTEXT,
    candidates: out("complete", [c04a, c04b], [], [s04a, s04b]),
    assessments: {
      "C-L04-1": assess("C-L04-1", "incompatible", "available",
        ["Package matches: 0805", "Voltage rating is at least 16 V"], ["Dielectric is Y5V, requirement is X5R"], [],
        "A required check fails, so this candidate does not meet the requirements whatever the explanation says.", [],
        ["Availability is a distributor listing and does not show compatibility."], activeLc("EP-C0805-106K25")),
      "C-L04-2": assess("C-L04-2", "undetermined", "not_checked",
        ["Package matches: 0805", "Dielectric is X5R", "Voltage rating is at least 16 V"], [], ["Tolerance not found in the sources"],
        "Three checks pass. The tolerance could not be checked because it is missing. Missing data is not a confirmed mismatch.",
        ["Capacitance tolerance"], ["Availability was not checked."],
        lifecycle("EP-C0805-106M16", "unknown", null, "Unknown", "Unknown.", "No lifecycle statement was retrieved.", [], []))
    },
    evidence: [e04a, e04b, s04a, s04b]
  };

  /* L05 */
  var e05 = ev("E-L05-1", "ET-X3225-25M", "End-of-life notice: the part is discontinued and no longer manufactured.", "example.invalid/mock-vendor/eol/ET-X3225-25M", "Mock Vendor end-of-life notice", "2025-12-01", "2026-03-31", []);
  var s05 = ev("E-L05-2", "ET-X3225-25MB", "Datasheet: 25 MHz crystal, 3225 package, operating -40 to 85 °C.", "example.invalid/mock-vendor/ET-X3225-25MB/datasheet", "Mock Vendor datasheet", "2026-01-14", null, []);
  var c05 = cand("C-L05-1", "ET-X3225-25M", "ET-X3225-25MB", "The manufacturer's named successor. Same frequency and package per the datasheet.", [s05]);
  var p5 = {
    line: line(5, 6, ["Q1", "1", "ET-X3225-25M", "CRYSTAL 25 MHz 3225", "3225"]),
    identity: identity("L05", "resolved", "ET-X3225-25M", ["ET-X3225-25M"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("ET-X3225-25M", "known", "Obsolete", "High", "High: the manufacturer has discontinued it. Any remaining stock is not a supported source.", "The manufacturer end-of-life notice is dated and effective 2026-03-31.", ["E-L05-1"], [e05], null,
      { ids: ["E-L05-1"], pcn: [{ evidence_id: "E-L05-1", category: "end_of_life", quote: "The part is discontinued and no longer manufactured." }] }),
    context: CONTEXT,
    candidates: out("complete", [c05], [], [s05]),
    assessments: {
      "C-L05-1": assess("C-L05-1", "compatible", "available", ["Package matches: 3225", "Temperature range covers -40 to 85 °C"], [], [],
        "The successor matches the package and temperature range. Load capacitance is not stated, so check it against the board before use. " + notApproval,
        ["Load capacitance"], [], activeLc("ET-X3225-25MB"))
    },
    evidence: [e05, s05]
  };

  /* L06 */
  var p6 = {
    line: line(6, 7, ["J2", "1", "CN-USBC-16P", "CONN USB-C 16 pin", "SMD"]),
    identity: identity("L06", "resolved", "CN-USBC-16P", ["CN-USBC-16P"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: out("unsupported", null, [issue("unsupported", "category_unsupported", "Connectors are not a supported part category in this prototype.", "L06")]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: []
  };

  /* L07 */
  var p7 = {
    line: line(7, 8, ["R7", "2", "", "RES 4.7k 5% 0402", "0402"]),
    identity: out("complete", { line_id: "L07", observed: [], candidates: [], selected: null, state: "unresolved",
      explanation: "The part number cell is empty. The description alone is not enough to name one part.", evidence_ids: [] },
      [issue("input", "missing_part_number", "The part number cell is empty.", "L07", "row 8")]),
    lifecycle: out("not_attempted", null, [issue("uncertainty", "identity_unresolved", "Lifecycle lookup needs a part number.", "L07")]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: []
  };

  /* L08 */
  var e08 = ev("E-L08-1", "EP-D0603-3V3", "Listed as in production.", "example.invalid/mock-vendor/EP-D0603-3V3", "Mock Vendor product page", null, null, []);
  var p8 = {
    line: line(8, 9, ["D4", "2", "EP-D0603-3V3", "DIODE ZENER 3.3 V 0603", "0603"]),
    identity: identity("L08", "resolved", "EP-D0603-3V3", ["EP-D0603-3V3"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("EP-D0603-3V3", "known", "Active", "Low", "No lifecycle risk found.", "The manufacturer product page lists the part as in production.", ["E-L08-1"], [e08]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: [e08]
  };

  /* L09 */
  var e09 = ev("E-L09-1", "XS-2210B", "Distributor listing shows the part number and price. It has no lifecycle field.", "example.invalid/mock-distributor-a/XS-2210B", "Mock Distributor A", null, null, ["The listing does not state a lifecycle status."]);
  var p9 = {
    line: line(9, 10, ["U9", "1", "XS-2210B", "LDO 1.2 V 1 A DFN8", "DFN8"]),
    identity: identity("L09", "resolved", "XS-2210B", ["XS-2210B"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("XS-2210B", "unknown", null, "Unknown", "Unknown: no source states a lifecycle status.",
      "The researcher checked the manufacturer site and two distributors. None states a lifecycle status, so the result stays unknown. Open question: does the manufacturer publish a lifecycle list for this family?", [ "E-L09-1" ], [e09], null, { ids: ["E-L09-1"] }),
    context: CONTEXT,
    candidates: out("complete", []),
    assessments: {}, evidence: [e09]
  };

  /* L10 */
  var e10 = ev("E-L10-1", "EP-C0603-104K50", "Listed as in production.", "example.invalid/mock-vendor/EP-C0603-104K50", "Mock Vendor product page", null, null, []);
  var p10 = {
    line: line(10, 11, ["C5", "12", "EP-C0603-104K50", "CAP 100 nF 50 V X7R 0603", "0603"]),
    identity: identity("L10", "resolved", "EP-C0603-104K50", ["EP-C0603-104K50"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("EP-C0603-104K50", "known", "Active", "Low", "No lifecycle risk found.", "The manufacturer product page lists the part as in production.", ["E-L10-1"], [e10]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: [e10]
  };

  /* L11 */
  var e11 = ev("E-L11-1", "EP-C0402-100N", "Listed as in production.", "example.invalid/mock-vendor/EP-C0402-100N", "Mock Vendor product page", null, null, []);
  var p11 = {
    line: line(11, 12, ["C30", "2", "EP-C0402-100N", "CAP 10 nF 50 V X7R 0402", "0402"]),
    identity: identity("L11", "resolved", "EP-C0402-100N", ["EP-C0402-100N"], [], "One part number in the file, matching one catalogue entry."),
    lifecycle: lifecycle("EP-C0402-100N", "known", "Active", "Low", "No lifecycle risk found.", "The manufacturer product page lists the part as in production.", ["E-L11-1"], [e11]),
    context: CONTEXT, candidates: out("not_attempted"), assessments: {}, evidence: [e11]
  };

  window.MOCK_BOM_HEADERS = HEAD;
  window.MOCK_RUN = {
    run_id: "run-mock-0001",
    input_source: "sample-bom.csv",
    ingestion: out("complete", null, []),
    parts: [p1, p2, p3, p4, p5, p6, p7, p8, p9, p10, p11],
    status: "complete",
    issues: []
  };
})();
