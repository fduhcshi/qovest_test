"""Read-only analysis of a frozen, selected-completion cohort. No service client.

Original scores and inputs remain intact. Calibration and protocol exclusions
are explicitly retrospective and must not be described as a held-out result.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from copy import deepcopy
from pathlib import Path

from ..models import CaseSpec, atomic_write, utcnow, write_json
from ..reporting.builder import csv_text
from .advanced import longitudinal_metrics
from .backtest import reference
from .rules import RuleEvaluator, structured_answer


def read_records(snapshot: Path) -> list[dict]:
    return sorted(
        [json.loads(p.read_text()) for p in (snapshot / "cases").glob("*/lifecycle.json")],
        key=lambda r: r["run_ref"],
    )


def numeric_score(evaluation):
    return next(s for s in evaluation["scores"] if s["metric_id"] == "numeric_fact_accuracy")


def protocol_exclusion(record, step, key):
    if (
        record["case_id"] == "report-04"
        and record["case"]["steps"][step].get("episode_step") == 5
        and key in {"forecast_net_profit", "eps", "scenario_price", "upside"}
    ):
        return "ambiguous_margin_instruction_all_five_conditions"
    return None


class FrozenStudy:
    def __init__(self, snapshot: Path, output: Path):
        self.snapshot = snapshot.resolve()
        self.output = output.resolve()
        if self.output.is_relative_to(self.snapshot):
            raise ValueError("derived_output_must_not_modify_snapshot")

    def run(self):
        records = read_records(self.snapshot)
        completed = [deepcopy(r) for r in records if r["status"] == "execution_completed"]
        if len(completed) != 27:
            raise ValueError("frozen_cohort_must_have_27_completed_cases")
        data = self.output / "data"
        data.mkdir(parents=True, exist_ok=True)
        targets = []
        metrics = []
        files = []
        case_rows = []
        modes = []
        timeline = []
        tools = []
        backtests = []
        alerts = []
        quotes = []
        for record in completed:
            case = CaseSpec(**record["case"])
            ref = record["run_ref"]
            root = self.snapshot / "cases" / ref
            current = []
            old_all = []
            for turn in record["business_turns"]:
                index = turn["step"]
                step = case.turns()[index]
                gold = step.get("gold", case.gold)
                turn_case = deepcopy(case)
                turn_case.sources = step.get("sources", case.sources)
                turn_case.as_of = step.get("as_of", case.as_of)
                original = turn["scores"]
                revised = RuleEvaluator().evaluate(
                    turn_case,
                    turn["text"],
                    self.output / "audit" / ref / f"turn-{index:03}",
                    gold=gold,
                )
                raw = numeric_score(original)["details"]
                fixed = numeric_score(revised)["details"]
                old_all.extend(raw)
                answer = structured_answer(turn["text"])
                claims = answer.get("claims", [])
                claim_map = (
                    {
                        c.get("metric"): c
                        for c in claims
                        if isinstance(c, dict) and isinstance(c.get("metric"), str)
                    }
                    if isinstance(claims, list)
                    else {}
                )
                for before, after in zip(raw, fixed):
                    key = after["metric"]
                    exclusion = protocol_exclusion(record, index, key)
                    row = {
                        "case_id": case.case_id,
                        "run_ref": ref,
                        "family": case.family,
                        "data_mode": case.data_mode,
                        "step": index,
                        "episode_step": step.get("episode_step"),
                        "condition": step.get("condition", turn.get("condition")),
                        "mode": turn.get("requested_mode", record["request_mode"]),
                        "metric": key,
                        "expected": after["expected"],
                        "actual": after.get("actual"),
                        "reported_unit": claim_map.get(key, {}).get("unit"),
                        "original_status": before["truth_status"],
                        "calibrated_status": after["truth_status"],
                        "audited_status": "excluded_protocol_ambiguity"
                        if exclusion
                        else after["truth_status"],
                        "exclusion_reason": exclusion,
                        "reclassified": before["truth_status"] != after["truth_status"],
                        "reason": after.get("reason"),
                        "evidence_file": f"cases/{ref}/turns/business-{index:03}/final_response.md",
                    }
                    targets.append(row)
                    current.append(row)
                for s in revised["scores"]:
                    metrics.append(
                        {
                            "case_id": case.case_id,
                            "family": case.family,
                            "step": index,
                            "condition": step.get("condition", turn.get("condition")),
                            "metric_id": s["metric_id"],
                            "value": s.get("value"),
                            "status": s["status"],
                            "n_evaluated": s.get("n_evaluated", 0),
                            "n_expected": s.get("n_expected", 0),
                            "n_unknown": s.get("n_unknown", 0),
                            "interpretation": "legacy_quote_and_gold_heuristic_not_semantic_hallucination_rate"
                            if s["metric_id"]
                            in {
                                "unsupported_claim_rate",
                                "evidence_support_rate",
                                "evidence_contradiction_rate",
                            }
                            else "predefined_contract_or_unadjudicated_metric",
                        }
                    )
                if "alerts" in gold:
                    values = [s for s in revised["scores"] if s["metric_id"].startswith("alert_")]
                    alerts.extend(
                        {
                            "case_id": case.case_id,
                            "metric": s["metric_id"],
                            "value": s.get("value"),
                            "details": s.get("details", []),
                        }
                        for s in values
                    )
                if case.case_id == "report-03":
                    modes.append(
                        {
                            "mode": turn.get("requested_mode"),
                            "case_id": case.case_id,
                            "original_correct": sum(d["truth_status"] == "correct" for d in raw),
                            "calibrated_correct": sum(
                                d["truth_status"] == "correct" for d in fixed
                            ),
                            "targets": len(raw),
                            "duration_seconds": turn.get("duration_seconds"),
                            "visible_tool_calls": turn.get("trace", {}).get("calls", 0),
                            "independent_cases": 1,
                        }
                    )
                calls_path = root / "turns" / f"business-{index:03}" / "tool_calls.json"
                calls = json.loads(calls_path.read_text()) if calls_path.exists() else []
                for call in calls:
                    tools.append(
                        {
                            "case_id": case.case_id,
                            "step": index,
                            "tool": call.get("toolKey"),
                            "phase": call.get("phase"),
                            "subtask_record": call.get("conversation_id")
                            != turn.get("conversation_id"),
                            "observation_key": hashlib.sha256(
                                f"{call.get('conversation_id')}:{call.get('message_id')}:{call.get('toolCallId')}".encode()
                            ).hexdigest()[:20],
                        }
                    )
                for evidence in revised.get("evidence_claims", []):
                    quotes.append(
                        {
                            "case_id": case.case_id,
                            "step": index,
                            "metric": evidence.get("metric"),
                            "claim_kind": evidence.get("claim_kind"),
                            "literal_quote_found": evidence.get("quote_found"),
                            "legacy_evidence_label": evidence.get("evidence_status"),
                            "semantic_support": "not_independently_adjudicated",
                        }
                    )
                # Preserve all revised scores for diagnostics; state metrics use the audited target policy.
                state_details = numeric_score(revised)["details"]
                audited_details = [
                    d for d in state_details if not protocol_exclusion(record, index, d["metric"])
                ]
                numeric_score(revised)["details"] = audited_details
                turn["scores"] = revised
            state_record = deepcopy(record)
            for index, step in enumerate(state_record["case"].get("steps", [])):
                numeric = step.get("gold", {}).get("numeric", {})
                for key in list(numeric):
                    if protocol_exclusion(record, index, key):
                        numeric.pop(key)
            timeline.extend(longitudinal_metrics(state_record)["rows"])
            artifact_manifest = root / "artifacts/manifest.json"
            artifacts = (
                json.loads(artifact_manifest.read_text()).get("artifacts", [])
                if artifact_manifest.exists()
                else []
            )
            for artifact in artifacts:
                local = artifact.get("local_file")
                path = root / "artifacts" / local if local else None
                digest = (
                    hashlib.sha256(path.read_bytes()).hexdigest()
                    if path and path.exists()
                    else None
                )
                parse_status = "not_obtained"
                if path and path.exists():
                    if path.suffix == ".json":
                        try:
                            json.loads(path.read_text())
                            parse_status = "valid_json"
                        except (ValueError, UnicodeError):
                            parse_status = "invalid_or_incomplete_json"
                    else:
                        parse_status = "obtained_not_semantically_validated"
                files.append(
                    {
                        "case_id": case.case_id,
                        "name": artifact.get("name"),
                        "collection_status": artifact["status"],
                        "recorded_integrity": artifact.get("integrity"),
                        "local_hash_matches_manifest": digest == artifact.get("sha256")
                        if digest and artifact.get("sha256")
                        else None,
                        "parse_status": parse_status,
                        "bytes": path.stat().st_size if path and path.exists() else None,
                    }
                )
            bt = record.get("verification", {}).get("backtest")
            if bt:
                data_input = case.evaluation_contract.get("backtest_input")
                row = {
                    "case_id": case.case_id,
                    "data_mode": case.data_mode,
                    "recorded_base_status": bt["status"],
                    "base_passed": bt.get("passed"),
                    "generated_code_received": bt.get(
                        "code_received",
                        any(
                            a.get("local_file", "").endswith(".py")
                            for a in artifacts
                            if a["status"] == "retrieved"
                        ),
                    ),
                    "input_data_accepted": bt.get("data_received"),
                    "metamorphic_checks": bt.get("metamorphic_checks", []),
                    "verification_mode": "saved_server_sandbox_result_plus_trusted_oracle_recomputation",
                }
                if data_input:
                    oracle = reference(data_input)
                    observed = bt.get("base", {}).get("output", {})
                    row.update(
                        oracle_gross=oracle["gross_total_return"],
                        observed_gross=observed.get("gross_total_return"),
                        oracle_net=oracle["net_total_return"],
                        observed_net=observed.get("net_total_return"),
                        oracle_positions=oracle["positions"],
                        observed_positions=observed.get("positions"),
                    )
                backtests.append(row)
            valid = [r for r in current if r["audited_status"] != "excluded_protocol_ambiguity"]
            known = [r for r in valid if r["audited_status"] != "unknown"]
            correct = sum(r["audited_status"] == "correct" for r in known)
            case_rows.append(
                {
                    "run_ref": ref,
                    "case_id": case.case_id,
                    "title": record["title"],
                    "family": case.family,
                    "mode": record["request_mode"],
                    "confirmed_mode": record.get("confirmed_mode"),
                    "status": "execution_completed",
                    "artifact_status": record["artifact_status"],
                    "evaluation_status": "rule_calibrated_semantics_pending",
                    "trace_source": "platform",
                    "data_mode": case.data_mode,
                    "repeat": 1,
                    "attempt": record.get("attempt", 1),
                    "base_run_ref": ref,
                    "steps_completed": len(record["business_turns"]),
                    "steps_expected": len(case.turns()),
                    "duration_seconds": sum(
                        t.get("duration_seconds", 0) for t in record["business_turns"]
                    ),
                    "tool_calls": sum(
                        t.get("trace", {}).get("calls", 0) for t in record["business_turns"]
                    ),
                    "numeric_accuracy": correct / len(known) if known else None,
                    "numeric_known": len(known),
                    "numeric_expected": len(valid),
                    "numeric_unknown": len(valid) - len(known),
                    "numeric_correct": correct,
                    "all_turn_numeric_errors": len(known) - correct,
                    "review_pending": len(record.get("evaluation", {}).get("review_items", [])),
                    "collection_messages": len(record.get("collection_turns", [])),
                    "error_code": None,
                    "protocol_excluded_targets": len(current) - len(valid),
                    "backtest_status": bt["status"] if bt else None,
                }
            )
        checks = []
        for condition in sorted({r["condition"] for r in targets if r["case_id"] == "report-04"}):
            subset = [
                r for r in targets if r["case_id"] == "report-04" and r["condition"] == condition
            ]
            valid = [r for r in subset if r["audited_status"] != "excluded_protocol_ambiguity"]
            checks.append(
                {
                    "condition": condition,
                    "turns": 6,
                    "original_targets": len(subset),
                    "audited_targets": len(valid),
                    "correct": sum(r["audited_status"] == "correct" for r in valid),
                    "incorrect": sum(r["audited_status"] == "incorrect" for r in valid),
                    "unknown": sum(r["audited_status"] == "unknown" for r in valid),
                    "excluded": len(subset) - len(valid),
                    "independent_episodes": 1,
                }
            )
        original_counts = dict(Counter(r["original_status"] for r in targets))
        calibrated_counts = dict(Counter(r["calibrated_status"] for r in targets))
        audited_counts = dict(Counter(r["audited_status"] for r in targets))
        summary = {
            "generated_at": utcnow(),
            "original_planned_cases": 40,
            "completed_cases": 27,
            "source_attempts": len(records),
            "data_modes": dict(Counter(r["data_mode"] for r in case_rows)),
            "business_turns": sum(r["steps_completed"] for r in case_rows),
            "numeric_targets_original": len(targets),
            "original_counts": original_counts,
            "calibrated_counts": calibrated_counts,
            "audited_counts": audited_counts,
            "rule_false_positives_resolved": sum(
                r["original_status"] == "incorrect" and r["calibrated_status"] == "correct"
                for r in targets
            ),
            "visible_tool_presentations": len(tools),
            "visible_tool_unique_keys": len({r["observation_key"] for r in tools}),
            "tool_types": len({r["tool"] for r in tools}),
            "artifact_case_statuses": dict(Counter(r["artifact_status"] for r in case_rows)),
            "backtest_base_statuses": dict(Counter(r["recorded_base_status"] for r in backtests)),
            "external_llm_calls": 0,
            "new_platform_tasks": 0,
            "cohort": "selected_completed_cases_not_random_sample",
            "semantic_review": "targeted_AI_assisted_inspection_not_independent_blinded_human_review",
            "protocol_exclusion": "all four forecast targets at T5 in all five conditions, not selected by correctness",
        }
        datasets = {
            "case_matrix": case_rows,
            "numeric_audit": targets,
            "metric_observations": metrics,
            "artifact_audit": files,
            "mode_comparison": modes,
            "longitudinal": timeline,
            "memory_conditions": checks,
            "tool_observations": tools,
            "backtest_audit": backtests,
            "alert_audit": alerts,
            "quote_audit": quotes,
        }
        for name, rows in datasets.items():
            write_json(data / (name + ".json"), rows)
            if name not in {"backtest_audit", "alert_audit"}:
                atomic_write(data / (name + ".csv"), csv_text(rows), private=True)
        write_json(data / "summary.json", summary)
        hashes = {
            str(p.relative_to(data)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(data.iterdir())
            if p.is_file()
        }
        write_json(
            self.output / "analysis_manifest.json",
            {
                "created_at": utcnow(),
                "source_archive_sha256": hashlib.sha256(
                    (
                        self.snapshot.parents[2] / "snapshots/research40-20261111-232355.tar.gz"
                    ).read_bytes()
                ).hexdigest()
                if (
                    self.snapshot.parents[2] / "snapshots/research40-20261111-232355.tar.gz"
                ).exists()
                else None,
                "source_case_files": {
                    r["case_id"]: hashlib.sha256(
                        (self.snapshot / "cases" / r["run_ref"] / "lifecycle.json").read_bytes()
                    ).hexdigest()
                    for r in completed
                },
                "analyzer_files_sha256": {
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                    for p in [
                        Path(__file__),
                        Path(__file__).with_name("rules.py"),
                        Path(__file__).with_name("advanced.py"),
                    ]
                },
                "derived_files_sha256": hashes,
                "original_data_modified": False,
                "posthoc_policy": True,
            },
        )
        return summary
