"""Opt-in live Qwen + DigiKey test. Run from the repository root with -m.

Never run this as part of the offline unit suite. Credentials stay in the local
DigiKey client, and only normalized public source records reach Qwen.
"""
from __future__ import annotations

import argparse
from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
import time
from typing import Any

from bom_scaffold.contracts import EvidenceResearchRequest
from bom_scaffold.lifecycle.evidence_records import SourceBatch
from bom_scaffold.lifecycle.evidence_researcher import EvidenceResearcher
from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.clients.model_client import OpenAICompatibleClient
# The lookup's client, so lookup and research share one change-notice call per part.
from bom_scaffold.lifecycle.service import _default_digikey_client
from bom_scaffold.lifecycle.sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--repetitions", type=int, default=3, choices=range(1, 6))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reference-case", action="store_true",
                        help="Use the frozen three-source YAGEO reference records instead of live DigiKey")
    parser.add_argument("--pcn-case", action="store_true",
                        help="Live NE555P with DigiKey change notices (needs the DigiKey user login)")
    args = parser.parse_args()
    if args.pcn_case:
        return pcn_case(args)
    client = OpenAICompatibleClient(args.base_url, timeout_seconds=60)
    source = None if args.reference_case else DigiKeyLifecycleSources(_default_digikey_client())
    reference = json.loads((Path(__file__).resolve().parents[2] / "tests/data/lifecycle/yageo_reference_records.json").read_text())
    request: EvidenceResearchRequest = {
        "subject": {"kind": "mpn", "value": "CC0402ZRY5V7BB104", "namespace": "YAGEO"},
        "lookup": {"status": "complete", "value": [], "issues": [], "evidence": []},
        "known_evidence": [],
        "questions": ["What lifecycle status does DigiKey report for this exact part?",
                      "Is there an explicit manufacturer lifecycle declaration?"],
    }
    source_description = reference["description"] if args.reference_case else "live DigiKey ProductDetails"
    report: dict[str, Any] = {"model": "Qwen/Qwen3-8B-AWQ", "source": source_description,
                              "started_at": datetime.now(timezone.utc).isoformat(), "runs": []}
    for _ in range(args.repetitions):
        responses: list[dict[str, Any]] = []
        batches = []

        def transport(payload: dict[str, Any]) -> dict[str, Any]:
            response = client(payload)
            responses.append(response)
            return response

        def search(identity):
            batch = (SourceBatch(deepcopy(reference["records"])) if source is None else source(identity))
            batches.append(deepcopy(batch))
            return batch

        hosts = (DIGIKEY_SOURCE_HOSTS | {"www.yageogroup.com", "www.lcsc.com"}
                 if args.reference_case else DIGIKEY_SOURCE_HOSTS)
        configure_evidence_researcher(
            EvidenceResearcher(transport, search, hosts, model=client.model)
        )
        started = time.monotonic()
        outcome = invoke_evidence_researcher(request)
        elapsed = round(time.monotonic() - started, 2)
        run = {"seconds": elapsed, "model_calls": len(responses), "outcome": outcome,
               "analysis_attempts": [{"finish_reason": r["choices"][0]["finish_reason"],
                                      "content": r["choices"][0]["message"].get("content")}
                                     for r in responses[-1:]]}
        report["runs"].append(run)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(run, indent=2), flush=True)
        assert outcome["status"] == "complete", "Live research did not complete"
        assert len(batches) == 1 and not batches[0].failure_codes
        records = batches[0].records
        # Change-notice records follow the DigiKey records when any are listed.
        assert len(records) >= 1 and len(outcome["evidence"]) >= len(records)
        for record, evidence in zip(records, outcome["evidence"]):
            for key in ("subject", "claim", "source_locator", "publisher", "retrieved_at",
                        "published_on", "effective_on", "limitations"):
                assert evidence[key] == record[key], f"Changed source field: {key}"
            assert evidence["evidence_id"].startswith("ev_")
        result = outcome["value"]
        assert result is not None and not result["identity_mismatches"] and not result["conflicts"]
        assert any("manufacturer" in gap.casefold() for gap in result["missing_information"])
        assert request["questions"][0] not in result["unresolved_questions"]
        final = json.loads(responses[-1]["choices"][0]["message"]["content"])
        reviews = {r["question_id"]: r for r in final["question_reviews"]}
        assert reviews["q0"]["remaining_gap"] is None and reviews["q0"]["supporting_record_ids"]
        assert reviews["q1"]["remaining_gap"]
    configure_evidence_researcher(None)


def pcn_case(args: argparse.Namespace) -> None:
    """PRD live smoke: at least 4 NE555P notices; the 2026 notice is a design/part change."""
    client = OpenAICompatibleClient(args.base_url, timeout_seconds=120)
    source = DigiKeyLifecycleSources(_default_digikey_client())
    request: EvidenceResearchRequest = {
        "subject": {"kind": "mpn", "value": "NE555P", "namespace": "Texas Instruments"},
        "lookup": {"status": "complete", "value": [], "issues": [], "evidence": []},
        "known_evidence": [],
        "questions": ["Has the manufacturer announced a change or discontinuance affecting this part?"],
    }
    runs: list[dict[str, Any]] = []
    for _ in range(args.repetitions):
        batches: list[SourceBatch] = []

        def search(identity: Any) -> SourceBatch:
            batch = source(identity)
            batches.append(batch)
            return batch

        configure_evidence_researcher(
            EvidenceResearcher(client, search, DIGIKEY_SOURCE_HOSTS, model=client.model)
        )
        started = time.monotonic()
        outcome = invoke_evidence_researcher(request)
        result = outcome["value"]
        run: dict[str, Any] = {"seconds": round(time.monotonic() - started, 2), "status": outcome["status"],
                               "issues": [i["code"] for i in outcome["issues"]],
                               "notices": [n.pcn_number for n in batches[0].notices] if batches else [],
                               "findings": [e["claim"] for e in outcome["evidence"]],
                               "pcn_classifications": result.get("pcn_classifications", []) if result else [],
                               "limitations": result["limitations"] if result else []}
        runs.append(run)
        print(json.dumps(run, indent=2), flush=True)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(runs, indent=2) + "\n", encoding="utf-8")
        assert result is not None, "Live research failed"
        assert len(run["notices"]) >= 4, "Expected at least 4 NE555P change notices"
        claims = {e["evidence_id"]: e["claim"] for e in outcome["evidence"]}
        design = [c for c in run["pcn_classifications"] if "20260326003.1" in claims[c["evidence_id"]]]
        assert design and design[0]["category"] == "design_or_part_change" and design[0]["quote"], \
            "The 2026 notice must be a verified design_or_part_change"
    configure_evidence_researcher(None)


if __name__ == "__main__":
    main()
