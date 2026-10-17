/* Synthetic demo data shaped like RunResult (bom_scaffold/contracts.py).
   Every part number, publisher and source below is invented for this prototype.
   The claims, evidence fields and check strings follow the real shapes Python
   writes (DigiKey status claims, 'lists <attribute> = "<value>"' records, and
   the check messages from assessment.py), so the UI reads a mock run and a live
   run the same way. Replace window.MOCK_RUN with the real RunResult when the
   coordinator is connected. */
(function () {
  "use strict";
  // One shared timestamp: a live run stamps each record as it is retrieved, but
  // the demo holds one value so its dates do not drift from run to run.
  var RETRIEVED = "2026-09-18T19:12:44.518002+00:00";
  var HEAD = ["Ref", "Qty", "Part number", "Description", "Package"];
  // One context per run, as integration.py builds it ("pinout" has no rule in
  // assessment.py, so every assessment lists it as not checked automatically).
  var CONTEXT = {
    scope: "replacement",
    requirements: ["supply_voltage_range", "temperature_range", "package", "pinout"],
    source_notes: ""
  };
  var SPEC = "Published catalogue value; test conditions are not restated.";
  var STOCK = "Snapshot of distributor stock; stock is not compatibility.";
  var DK_STATUS = "DigiKey is a distributor; its status may differ from the manufacturer's lifecycle status.";
  var SUBSTITUTE = "A distributor's equivalence claim, not an approval.";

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
  // "unsupported" is an IdentityResult state, not an Outcome status, so the
  // outcome is always "complete" and the state carries the doubt. Optional
  // issues hold the identity notes (an empty part-number cell, a shifted row).
  function identity(line, state, selected, observed, candidates, explanation, issues) {
    return out("complete", {
      line_id: line, observed: observed.map(pid), candidates: candidates.map(pid),
      selected: selected ? pid(selected) : null, state: state, explanation: explanation, evidence_ids: []
    }, issues);
  }
  // risk_level is required on LifecycleResult: "Low" | "Medium" | "High" | "Unknown".
  // Python decides it in assess_lifecycle; the UI only displays it, so each
  // fixture states its own level rather than deriving one from the summary text.
  // Optional status defaults to "complete"; issues carries the lookup or
  // light-check notes; ai: { ids, pcn } fills the Evidence Researcher fields.
  function lifecycle(part, state, label, level, risk, explanation, ids, evidence, status, ai, issues) {
    var value = {
      subject: pid(part), state: state, lifecycle_label: label,
      risk_level: level, risk_summary: risk, explanation: explanation, evidence_ids: ids
    };
    if (ai) { value.ai_evidence_ids = ai.ids; value.pcn_classifications = ai.pcn || []; }
    return out(status || "complete", value, issues, evidence);
  }
  function line(n, row, cells) {
    return {
      line_id: "L" + (n < 10 ? "0" : "") + n, source_file: "sample-bom.csv",
      source_location: "sample-bom.csv row " + row, raw_cells: cells, headers: HEAD
    };
  }
  function cand(id, original, proposed, reason, specs) {
    return { candidate_id: id, original: pid(original), proposed: pid(proposed), reason: reason, specifications: specs, evidence_ids: specs.map(function (s) { return s.evidence_id; }) };
  }
  // checks_not_run and evidence_ids are appended last: assessment.py fills them
  // from the requirement keys and from the records each check actually paired.
  function assess(id, tech, avail, passed, failed, unknown, explanation, missing, limits, lc, notRun, ids) {
    return out("complete", {
      candidate_id: id, technical_status: tech, availability_status: avail, checks_passed: passed, checks_failed: failed,
      checks_unknown: unknown, explanation: explanation, missing_information: missing, limitations: limits,
      evidence_ids: ids || [], lifecycle: lc, checks_not_run: notRun || []
    });
  }

  /* L01 -- Active, so no replacement search ran. */
  var e01 = ev("ev_01aa000001", "EP-R0603-10K1", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/EP-R0603-10K1/1000001", "DigiKey", null, null, [DK_STATUS]);
  var p1 = {
    line: line(1, 2, ["R12", "4", "EP-R0603-10K1", "RES 10k 1% 0603", "0603"]),
    identity: identity("L01", "resolved", "EP-R0603-10K1", ["EP-R0603-10K1"], [],
      'Resolved: manufacturer part number "EP-R0603-10K1" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("EP-R0603-10K1", "known", "ACTIVE", "Low", "Low: DigiKey lists this part as Active.",
      "DigiKey lists this part as Active (retrieved 2026-09-18).", ["ev_01aa000001"], [e01]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("operational", "alternatives_not_attempted",
      "No alternatives were searched: the risk level is Low.", "line:L01", "sample-bom.csv row 2")]),
    assessments: {}, evidence: [e01]
  };

  /* L02 -- NRND, so a replacement search ran. It is also the one line whose
     records carry named parameters (assessment.py reads a requirement only out
     of 'DigiKey lists <attribute> = "<value>"'): the original publishes voltage
     and package but no temperature, so two checks pass, package fails on the
     second candidate, and the temperature check stays unknown. Availability
     reads "unknown" because a candidate's status claim contains the substring
     "discontinued" ("Discontinued=False") and _UNAVAILABLE_KEYWORDS matches it. */
  var e02 = ev("ev_1042a0aa00", "XS-1042A", "DigiKey reports ProductStatus='Not For New Designs', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042A/1000002", "DigiKey", null, null, [DK_STATUS]);
  var v02o = ev("ev_1042a0aa01", "XS-1042A", 'DigiKey lists Voltage - Supply = "1.8V ~ 3.6V"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042A/1000002", "DigiKey", null, null, [SPEC]);
  var k02o = ev("ev_1042a0aa02", "XS-1042A", 'DigiKey lists Package / Case = "0603"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042A/1000002", "DigiKey", null, null, [SPEC]);
  var v02a = ev("ev_1042b0bb01", "XS-1042B", 'DigiKey lists Voltage - Supply = "1.8V ~ 3.6V"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042B/1000009", "DigiKey", null, null, [SPEC]);
  var k02a = ev("ev_1042b0bb02", "XS-1042B", 'DigiKey lists Package / Case = "0603"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042B/1000009", "DigiKey", null, null, [SPEC]);
  var t02a = ev("ev_1042b0bb03", "XS-1042B", 'DigiKey lists Operating Temperature = "-40°C ~ 85°C"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042B/1000009", "DigiKey", null, null, [SPEC]);
  var q02a = ev("ev_1042b0bb04", "XS-1042B", "DigiKey reported 15738 units available",
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042B/1000009", "DigiKey", null, null, [STOCK]);
  // The shape DigiKey uses most often for a candidate: it calls the match, it does not prove it.
  var u02a = ev("ev_1042b0bb06", "XS-1042B", 'DigiKey lists this part as a "Direct" substitute',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042B/1000009", "DigiKey", null, null, [SUBSTITUTE]);
  var s02a = ev("ev_1042b0bb05", "XS-1042B", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1042B/1000009", "DigiKey", null, null, [DK_STATUS]);
  var v02b = ev("ev_1080c0cc01", "XS-1080C", 'DigiKey lists Voltage - Supply = "1.8V ~ 3.6V"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1080C/1000010", "DigiKey", null, null, [SPEC]);
  var k02b = ev("ev_1080c0cc02", "XS-1080C", 'DigiKey lists Package / Case = "0805"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1080C/1000010", "DigiKey", null, null, [SPEC]);
  var t02b = ev("ev_1080c0cc03", "XS-1080C", 'DigiKey lists Operating Temperature = "-40°C ~ 85°C"',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1080C/1000010", "DigiKey", null, null, [SPEC]);
  var q02b = ev("ev_1080c0cc04", "XS-1080C", "DigiKey reported 4200 units available",
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1080C/1000010", "DigiKey", null, null, [STOCK]);
  var u02b = ev("ev_1080c0cc06", "XS-1080C", 'DigiKey lists this part as a "Direct" substitute',
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1080C/1000010", "DigiKey", null, null, [SUBSTITUTE]);
  var s02b = ev("ev_1080c0cc05", "XS-1080C", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-1080C/1000010", "DigiKey", null, null, [DK_STATUS]);
  var c02a = cand("C-L02-1", "XS-1042A", "XS-1042B",
    "DigiKey lists the part XS-1042B as a 'Direct' substitute and reports 15738 units available.",
    [v02a, k02a, t02a, q02a, u02a]);
  var c02b = cand("C-L02-2", "XS-1042A", "XS-1080C",
    "DigiKey lists the part XS-1080C as a 'Direct' substitute and reports 4200 units available.",
    [v02b, k02b, t02b, q02b, u02b]);
  // The exact strings assessment.py builds, so the UI's comparison table is real.
  var chVolt = "Same or wider voltage range: 1.8V-3.6V within required 1.8V-3.6V";
  var chPkgOk = "Same package: '0603' matches required '0603'";
  var chPkgBad = "Same package: '0805' does not match required '0603'";
  var chTemp = "Same or wider temperature range: no C-range data for original";
  var chVoltUnk = "Same or wider voltage range: no V-range data for original";
  var chPkgUnk = "Same package: no package data for original";
  var chPinout = "pinout: not checked automatically";
  var explOk = "2 of 3 requirements checked; 0 failed; 1 unknown for lack of specification data. Not checked automatically, so check by hand: pinout.";
  var explBad = "1 of 3 requirements checked; 1 failed; 1 unknown for lack of specification data. Not checked automatically, so check by hand: pinout.";
  var explNone = "0 of 3 requirements checked; 0 failed; 3 unknown for lack of specification data. Not checked automatically, so check by hand: pinout.";
  // The near-miss wording finder.py falls back to when the model cannot help.
  var nearC1 = "XS-1042B did not pass its checks. Passed: " + chVolt + ", " + chPkgOk + ". No published value for: " + chTemp + ". Whether any of this can be accepted is a human decision.";
  var nearC2 = "XS-1080C did not pass its checks. Failed: " + chPkgBad + ". Passed: " + chVolt + ". No published value for: " + chTemp + ". Whether any of this can be accepted is a human decision.";
  var p2 = {
    line: line(2, 3, ["U3", "1", "XS-1042A", "IC SUPERVISOR 3.3V", "0603"]),
    identity: identity("L02", "resolved", "XS-1042A", ["XS-1042A"], [],
      'Resolved: manufacturer part number "XS-1042A" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("XS-1042A", "known", "NRND", "Medium", "Medium: DigiKey lists this part as Not For New Designs.",
      "DigiKey lists this part as Not For New Designs (retrieved 2026-09-18).", ["ev_1042a0aa00"], [e02]),
    context: CONTEXT,
    candidates: out("complete", [c02a, c02b], [
      issue("uncertainty", "alternatives_missing_information", "Not established by the sources: published specifications.", "candidate:C-L02-1"),
      issue("uncertainty", "alternatives_missing_information", "Not established by the sources: published specifications.", "candidate:C-L02-2"),
      issue("uncertainty", "alternatives_question", "Are the published specifications of the candidates compatible with the original part?", "line:L02", "sample-bom.csv row 3"),
      issue("uncertainty", "alternatives_none_passed", "None of the 2 candidates passed its checks; the Alternative Finder explains each near miss.", "line:L02", "sample-bom.csv row 3"),
      issue("uncertainty", "alternatives_near_miss", nearC1, "candidate:C-L02-1"),
      issue("uncertainty", "alternatives_near_miss", nearC2, "candidate:C-L02-2")
    ], [v02o, k02o, v02a, k02a, t02a, q02a, v02b, k02b, t02b, q02b]),
    assessments: {
      "C-L02-1": assess("C-L02-1", "undetermined", "unknown",
        [chVolt, chPkgOk], [], [chTemp], explOk, ["temperature_range"], [],
        lifecycle("XS-1042B", "known", "ACTIVE", "Low", "Low: DigiKey lists this part as Active.",
          "DigiKey lists this part as Active (retrieved 2026-09-18).", ["ev_1042b0bb05"], [s02a], null, { ids: [], pcn: [] }),
        [chPinout], ["ev_1042a0aa01", "ev_1042a0aa02", "ev_1042b0bb01", "ev_1042b0bb02"]),
      "C-L02-2": assess("C-L02-2", "incompatible", "unknown",
        [chVolt], [chPkgBad], [chTemp], explBad, ["temperature_range"], [],
        lifecycle("XS-1080C", "known", "ACTIVE", "Low", "Low: DigiKey lists this part as Active.",
          "DigiKey lists this part as Active (retrieved 2026-09-18). Limitation: change notices not checked, so a manufacturer change or discontinuance announcement would not appear here.",
          ["ev_1080c0cc05"], [s02b], "partial", { ids: [], pcn: [] }, [
            issue("operational", "digikey_pcn_skipped", "This was a light check: change notices not checked, so no manufacturer change or discontinuance announcement was looked for.", "lookup_lifecycle:XS-1080C"),
            issue("operational", "research_light_check", "This was a light check: change notices not checked, so the Evidence Researcher was not run either.", "research_if_needed:XS-1080C")
          ]),
        [chPinout], ["ev_1042a0aa01", "ev_1042a0aa02", "ev_1080c0cc01", "ev_1080c0cc02"])
    },
    evidence: [e02, v02o, k02o, v02a, k02a, t02a, q02a, v02b, k02b, t02b, q02b, s02a, s02b]
  };

  /* L03 -- the row has a value under no header, so identity is ambiguous and
     the lifecycle lookup is blocked. */
  var p3 = {
    line: line(3, 4, ["U7", "2", "LDO-33-EX / LDO-33-EXA", "LDO 3.3 V 500 mA", "SOT-223", "REEL"]),
    identity: identity("L03", "ambiguous", null, ["LDO-33-EX / LDO-33-EXA"], ["LDO-33-EX", "LDO-33-EXA"],
      "The row has values under no header, so its columns may be shifted. Two part numbers are in the cell and neither was selected.",
      [issue("uncertainty", "cells_without_header", "Identity not selected: the row has values under no header, so its columns may be shifted.", "prepare_identity:line L03", "sample-bom.csv row 4")]),
    lifecycle: out("not_attempted", null, [issue("uncertainty", "lifecycle_blocked_by_identity", "Lifecycle lookup needs one resolved manufacturer part number.", "line:L03", "sample-bom.csv row 4")]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("operational", "alternatives_not_attempted", "No alternatives were searched: replacement search needs one resolved manufacturer part number.", "line:L03", "sample-bom.csv row 4")]),
    assessments: {}, evidence: []
  };

  /* L04 -- DigiKey active, an end-of-life notice with no verified quote, so the
     lifecycle is left open (conflicting) and the replacement search failed. */
  var e04 = ev("ev_04aa000001", "EP-C0805-106K16", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/EP-C0805-106K16/1000004", "DigiKey", null, null, [DK_STATUS]);
  var n04 = ev("ev_04aa000002", "EP-C0805-106K16",
    "DigiKey PCN without description (PCN date unknown): end_of_life per DigiKey PcnType 'PCN Obsolescence/EOL'; no notice document was available.",
    "https://www.digikey.com/en/products/detail/mock-vendor/EP-C0805-106K16/1000004", "DigiKey", null, null,
    ["DigiKey lists this notice without a readable document.", "No notice document was available; only DigiKey's PcnType signals end of life."]);
  var p4 = {
    line: line(4, 5, ["C21", "6", "EP-C0805-106K16", "CAP 10 uF 16 V X5R 0805", "0805"]),
    identity: identity("L04", "resolved", "EP-C0805-106K16", ["EP-C0805-106K16"], [],
      'Resolved: manufacturer part number "EP-C0805-106K16" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("EP-C0805-106K16", "conflicting", null, "High",
      "High: 1 end-of-life notice without a verified quote (date unknown), check this notice by hand; also DigiKey lists this part as Active.",
      "DigiKey lists this part as Active (retrieved 2026-09-18). DigiKey change notice with no date reports end of life; it has no verified quote. The end-of-life notice has no verified quote and DigiKey does not confirm it, so the lifecycle is left open until the notice is checked.",
      ["ev_04aa000001", "ev_04aa000002"], [e04, n04], null,
      { ids: ["ev_04aa000002"], pcn: [{ evidence_id: "ev_04aa000002", category: "end_of_life", quote: null }] }),
    context: CONTEXT,
    candidates: out("failed", null, [issue("operational", "w4_live_calls_disabled", "The nexar search could not be completed.", "w4:crosses:nexar")]),
    assessments: {}, evidence: [e04, n04]
  };

  /* L05 -- Obsolete, so a replacement search ran and came back partial. The one
     candidate publishes no specifications, so every check stays unknown and it
     pairs no evidence ids. */
  var e05 = ev("ev_05aa000001", "ET-X3225-25M",
    "DigiKey reports ProductStatus='Obsolete', EndOfLife=False, Discontinued=False, DateLastBuyChance='2026-03-31'.",
    "https://www.digikey.com/en/products/detail/mock-vendor/ET-X3225-25M/1000005", "DigiKey", null, null, [DK_STATUS]);
  var s05 = ev("ev_05bb000001", "ET-X3225-25MB", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/ET-X3225-25MB/1000011", "DigiKey", null, null, [DK_STATUS]);
  var c05 = cand("C-L05-1", "ET-X3225-25M", "ET-X3225-25MB",
    "DigiKey lists the part ET-X3225-25MB as a 'Direct' substitute and reports 8700 units available.", []);
  var nearC5 = "ET-X3225-25MB did not pass its checks. No published value for: " + chVoltUnk + ", " + chTemp + ", " + chPkgUnk + ". Whether any of this can be accepted is a human decision.";
  var p5 = {
    line: line(5, 6, ["Q1", "1", "ET-X3225-25M", "CRYSTAL 25 MHz 3225", "3225"]),
    identity: identity("L05", "resolved", "ET-X3225-25M", ["ET-X3225-25M"], [],
      'Resolved: manufacturer part number "ET-X3225-25M" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("ET-X3225-25M", "known", "OBSOLETE", "High",
      "High: DigiKey lists this part as Obsolete; last buy date passed 2026-03-31.",
      "DigiKey lists this part as Obsolete (retrieved 2026-09-18). The last buy date 2026-03-31 has passed.",
      ["ev_05aa000001"], [e05]),
    context: CONTEXT,
    candidates: out("partial", [c05], [
      issue("operational", "w4_live_calls_disabled", "The nexar search could not be completed.", "w4:crosses:nexar"),
      issue("uncertainty", "alternatives_missing_information", "Not established by the sources: published specifications.", "candidate:C-L05-1"),
      issue("uncertainty", "alternatives_question", "Are the published specifications of the candidates compatible with the original part?", "line:L05", "sample-bom.csv row 6"),
      issue("uncertainty", "alternatives_none_passed", "None of the 1 candidates passed its checks; the Alternative Finder explains each near miss.", "line:L05", "sample-bom.csv row 6"),
      issue("uncertainty", "alternatives_near_miss", nearC5, "candidate:C-L05-1")
    ], []),
    assessments: {
      "C-L05-1": assess("C-L05-1", "undetermined", "unavailable", [], [], [chVoltUnk, chTemp, chPkgUnk],
        explNone, ["supply_voltage_range", "temperature_range", "package"], [],
        lifecycle("ET-X3225-25MB", "known", "ACTIVE", "Low", "Low: DigiKey lists this part as Active.",
          "DigiKey lists this part as Active (retrieved 2026-09-18).", ["ev_05bb000001"], [s05], null, { ids: [], pcn: [] }),
        [chPinout], [])
    },
    evidence: [e05, s05]
  };

  /* L06 -- a fiducial mark, not a purchasable part: identity is unsupported, so
     the lookup refuses the subject rather than inventing one. */
  var p6 = {
    line: line(6, 7, ["FID1", "1", "FIDUCIAL1", "FIDUCIAL MARK 1 mm", "FIDUCIAL"]),
    identity: identity("L06", "unsupported", null, [], [],
      "The row reads as a board feature, not a purchased part.",
      [issue("unsupported", "board_feature", '"FIDUCIAL1" is a fiducial mark, not a purchased part.', "prepare_identity:line L06", "sample-bom.csv row 7")]),
    lifecycle: out("unsupported", null, [issue("unsupported", "lifecycle_identity_unsupported", "DigiKey lifecycle lookup does not support identity kind 'other'.", "lookup_lifecycle:FIDUCIAL1")]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("operational", "alternatives_not_attempted", "No alternatives were searched: replacement search needs one resolved manufacturer part number.", "line:L06", "sample-bom.csv row 7")]),
    assessments: {}, evidence: []
  };

  /* L07 -- the part-number cell is empty, so identity is unresolved. */
  var p7 = {
    line: line(7, 8, ["R7", "2", "", "RES 4.7k 5% 0402", "0402"]),
    identity: out("complete", { line_id: "L07", observed: [], candidates: [], selected: null, state: "unresolved",
      explanation: "The part-number cell is empty and no distributor number is given, so no part number was selected.", evidence_ids: [] },
      [issue("input", "missing_identifier", "The part-number cell is empty and no distributor number is given.", "prepare_identity:line L07", "sample-bom.csv row 8")]),
    lifecycle: out("not_attempted", null, [issue("uncertainty", "lifecycle_blocked_by_identity", "Lifecycle lookup needs one resolved manufacturer part number.", "line:L07", "sample-bom.csv row 8")]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("operational", "alternatives_not_attempted", "No alternatives were searched: replacement search needs one resolved manufacturer part number.", "line:L07", "sample-bom.csv row 8")]),
    assessments: {}, evidence: []
  };

  /* L08 -- NRND, so a replacement search ran and found none. */
  var e08 = ev("ev_08aa000001", "EP-D0603-3V3", "DigiKey reports ProductStatus='Not For New Designs', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/EP-D0603-3V3/1000008", "DigiKey", null, null, [DK_STATUS]);
  var p8 = {
    line: line(8, 9, ["D4", "2", "EP-D0603-3V3", "DIODE ZENER 3.3 V 0603", "0603"]),
    identity: identity("L08", "resolved", "EP-D0603-3V3", ["EP-D0603-3V3"], [],
      'Resolved: manufacturer part number "EP-D0603-3V3" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("EP-D0603-3V3", "known", "NRND", "Medium", "Medium: DigiKey lists this part as Not For New Designs.",
      "DigiKey lists this part as Not For New Designs (retrieved 2026-09-18).", ["ev_08aa000001"], [e08]),
    context: CONTEXT,
    candidates: out("complete", [], [issue("uncertainty", "alternatives_question", "No replacement candidates were established: digikey answered but listed no alternatives; nexar could not be reached.", "line:L08", "sample-bom.csv row 9")], []),
    assessments: {}, evidence: [e08]
  };

  /* L09 -- DigiKey stopped selling it, so the risk stays Unknown and no search
     runs automatically. */
  var e09 = ev("ev_09aa000001", "XS-2210B", "DigiKey reports ProductStatus='Discontinued at DigiKey', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/XS-2210B/1000009", "DigiKey", null, null, [DK_STATUS]);
  var p9 = {
    line: line(9, 10, ["U9", "1", "XS-2210B", "LDO 1.2 V 1 A DFN8", "DFN8"]),
    identity: identity("L09", "resolved", "XS-2210B", ["XS-2210B"], [],
      'Resolved: manufacturer part number "XS-2210B" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("XS-2210B", "unknown", "UNKNOWN", "Unknown", "Unknown: DigiKey stopped selling this part; the manufacturer may still make it.",
      "DigiKey lists this part as Discontinued at DigiKey (retrieved 2026-09-18). This means only DigiKey stopped selling it, not necessarily the manufacturer.",
      ["ev_09aa000001"], [e09]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("uncertainty", "alternatives_flagged_unknown_risk", "The risk level is Unknown, so no alternatives were searched automatically; check this part's lifecycle by hand.", "line:L09", "sample-bom.csv row 10")]),
    assessments: {}, evidence: [e09]
  };

  /* L10 -- Active, so no replacement search ran. */
  var e10 = ev("ev_10aa000001", "EP-C0603-104K50", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/EP-C0603-104K50/1000010", "DigiKey", null, null, [DK_STATUS]);
  var p10 = {
    line: line(10, 11, ["C5", "12", "EP-C0603-104K50", "CAP 100 nF 50 V X7R 0603", "0603"]),
    identity: identity("L10", "resolved", "EP-C0603-104K50", ["EP-C0603-104K50"], [],
      'Resolved: manufacturer part number "EP-C0603-104K50" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("EP-C0603-104K50", "known", "ACTIVE", "Low", "Low: DigiKey lists this part as Active.",
      "DigiKey lists this part as Active (retrieved 2026-09-18).", ["ev_10aa000001"], [e10]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("operational", "alternatives_not_attempted",
      "No alternatives were searched: the risk level is Low.", "line:L10", "sample-bom.csv row 11")]),
    assessments: {}, evidence: [e10]
  };

  /* L11 -- Active, so no replacement search ran. */
  var e11 = ev("ev_11aa000001", "EP-C0402-100N", "DigiKey reports ProductStatus='Active', EndOfLife=False, Discontinued=False.",
    "https://www.digikey.com/en/products/detail/mock-vendor/EP-C0402-100N/1000011", "DigiKey", null, null, [DK_STATUS]);
  var p11 = {
    line: line(11, 12, ["C30", "2", "EP-C0402-100N", "CAP 10 nF 50 V X7R 0402", "0402"]),
    identity: identity("L11", "resolved", "EP-C0402-100N", ["EP-C0402-100N"], [],
      'Resolved: manufacturer part number "EP-C0402-100N" from mock-vendor (part-number column "Part number").'),
    lifecycle: lifecycle("EP-C0402-100N", "known", "ACTIVE", "Low", "Low: DigiKey lists this part as Active.",
      "DigiKey lists this part as Active (retrieved 2026-09-18).", ["ev_11aa000001"], [e11]),
    context: CONTEXT,
    candidates: out("not_attempted", null, [issue("operational", "alternatives_not_attempted",
      "No alternatives were searched: the risk level is Low.", "line:L11", "sample-bom.csv row 12")]),
    assessments: {}, evidence: [e11]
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
