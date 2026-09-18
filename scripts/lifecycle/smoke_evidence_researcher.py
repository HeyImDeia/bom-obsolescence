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
from bom_scaffold.lifecycle.digikey import DigiKeyClient
from bom_scaffold.lifecycle.evidence_records import SourceBatch
from bom_scaffold.lifecycle.evidence_researcher import EvidenceResearcher, OpenAICompatibleClient
from bom_scaffold.lifecycle import configure_evidence_researcher, invoke_evidence_researcher
from bom_scaffold.lifecycle.sources import DIGIKEY_SOURCE_HOSTS, DigiKeyLifecycleSources


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000/v1")
    parser.add_argument("--repetitions", type=int, default=3, choices=range(1, 6))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--reference-case", action="store_true",
                        help="Use the frozen three-source YAGEO reference records instead of live DigiKey")
    args = parser.parse_args()
    client = OpenAICompatibleClient(args.base_url, timeout_seconds=60)
    source = None if args.reference_case else DigiKeyLifecycleSources(DigiKeyClient.from_environment())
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
        configure_evidence_researcher(EvidenceResearcher(transport, search, hosts))
        started = time.monotonic()
        outcome = invoke_evidence_researcher(request)
        elapsed = round(time.monotonic() - started, 2)
        run = {"seconds": elapsed, "model_calls": len(responses), "outcome": outcome,
               "analysis_attempts": [{"finish_reason": r["choices"][0]["finish_reason"],
                                      "content": r["choices"][0]["message"].get("content")}
                                     for r in responses[1:]]}
        report["runs"].append(run)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(run, indent=2), flush=True)
        assert outcome["status"] == "complete", "Live research did not complete"
        assert len(batches) == 1 and not batches[0].failure_codes
        records = batches[0].records
        assert len(records) >= 1 and len(outcome["evidence"]) == len(records)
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


if __name__ == "__main__":
    main()
