"""Closed-world financial checks; open-ended semantic uncertainty remains explicit."""

from __future__ import annotations

import ast
import math
import operator
from dataclasses import asdict

from ..models import CaseSpec, Score


def calculate(expression: str, inputs: dict) -> float:
    operations = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
    }

    def visit(node, depth=0):
        if depth > 20:
            raise ValueError("formula_too_deep")
        if isinstance(node, ast.Expression):
            return visit(node.body, depth + 1)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in inputs:
            return float(inputs[node.id])
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return (-1 if isinstance(node.op, ast.USub) else 1) * visit(node.operand, depth + 1)
        if isinstance(node, ast.BinOp) and type(node.op) in operations:
            return operations[type(node.op)](
                visit(node.left, depth + 1), visit(node.right, depth + 1)
            )
        raise ValueError("unsupported_formula")

    value = visit(ast.parse(expression, mode="eval"))
    if not math.isfinite(value):
        raise ValueError("nonfinite_formula")
    return value


def normalize_number(value, unit=None):
    if isinstance(value, bool):
        raise ValueError("boolean_number")
    implicit_percent = isinstance(value, str) and value.strip().endswith("%")
    number = float(value.strip().replace(",", "").rstrip("%") if isinstance(value, str) else value)
    if not math.isfinite(number):
        raise ValueError("nonfinite_number")
    if isinstance(unit, str) and unit.startswith("小数比率（") and unit.endswith("）"):
        unit = "小数比率"
    aliases = {
        "元": ("CNY", 1),
        "CNY": ("CNY", 1),
        "CNY_million": ("CNY", 1e6),
        "百万元人民币": ("CNY", 1e6),
        "CNY_100M": ("CNY", 1e8),
        "百万元": ("CNY", 1e6),
        "万元": ("CNY", 1e4),
        "亿元": ("CNY", 1e8),
        "USD": ("USD", 1),
        "USD_million": ("USD", 1e6),
        "百万美元": ("USD", 1e6),
        "USD_billion": ("USD", 1e9),
        "ratio": ("ratio", 1),
        "SCALAR": ("ratio", 1),
        "小数比率": ("ratio", 1),
        "比率": ("ratio", 1),
        "decimal": ("ratio", 1),
        "%": ("ratio", 0.01),
        "percent": ("ratio", 0.01),
        "CNY/share": ("CNY/share", 1),
        "CNY_PER_SHARE": ("CNY/share", 1),
        "元/股": ("CNY/share", 1),
        "count": ("count", 1),
        "contracts": ("count", 1),
    }
    base, factor = aliases.get(unit, (unit, 1))
    if implicit_percent:
        base, factor = "ratio", 0.01
    return number * factor, base


def ratio(metric, success, total, *, unknown=0, method="predefined_contract", details=None):
    return Score(
        metric,
        "scored" if total else "needs_review" if unknown else "not_applicable",
        success / total if total else None,
        total,
        total + unknown,
        unknown,
        method,
        details or [],
    )


def evaluate_contract(case: CaseSpec, answer: dict, numeric_details: list, gold: dict) -> dict:
    claims = answer.get("claims", [])
    claims = [c for c in claims if isinstance(c, dict)] if isinstance(claims, list) else []
    sources = {s["source_id"]: s for s in case.sources}
    numeric = {r["metric"]: r for r in numeric_details}
    evidence = []
    kind_checks = []
    formula_checks = []
    confidence = []
    claim_consistency = []
    for claim in claims:
        key = claim.get("metric")
        if not isinstance(key, str):
            continue
        refs = claim.get("source_ids", [])
        refs = refs if isinstance(refs, list) else []
        registered = [sources[r] for r in refs if isinstance(r, str) and r in sources]
        quote = claim.get("source_quote") or claim.get("evidence_quote")
        quote_found = (
            isinstance(quote, str)
            and bool(quote.strip())
            and any(quote in str(s.get("text", "")) for s in registered)
        )
        row = {
            "metric": key,
            "claim_kind": claim.get("kind"),
            "source_ids": refs,
            "quote_found": quote_found,
            "evidence_status": "ambiguous",
            "method": "closed_world_gold_and_quote"
            if case.data_mode == "controlled"
            else "quote_location_only",
        }
        expected_kind = gold.get("claim_kinds", {}).get(key)
        if expected_kind:
            kind_checks.append(claim.get("kind") == expected_kind)
        if case.data_mode == "controlled":
            if not registered or not quote_found:
                row["evidence_status"] = "missing"
            elif key in numeric:
                if numeric[key]["truth_status"] == "correct":
                    row["evidence_status"] = "supported"
                elif numeric[key]["truth_status"] == "incorrect":
                    row["evidence_status"] = "contradicted"
            elif claim.get("kind") == "disclosed_fact" and key not in gold.get("input_metrics", []):
                row["evidence_status"] = "missing"
        if key in numeric and claim.get("value") is not None:
            try:
                same = math.isclose(
                    float(claim["value"]), float(numeric[key]["actual"]), abs_tol=1e-6, rel_tol=1e-7
                )
                claim_consistency.append(same)
                if not same:
                    row["evidence_status"] = "ambiguous"
                    row["reason"] = "claim_value_differs_from_metric"
            except (TypeError, ValueError, OverflowError):
                claim_consistency.append(False)
        if key in gold.get("formulas", {}):
            try:
                independent = calculate(gold["formulas"][key], gold["formula_inputs"])
                target = gold["numeric"][key]
                target = target["value"] if isinstance(target, dict) else target
                formula_checks.append(math.isclose(independent, float(target), abs_tol=1e-6))
            except (KeyError, TypeError, ValueError, ZeroDivisionError):
                formula_checks.append(False)
        try:
            probability = float(claim.get("confidence"))
            truth = numeric.get(key, {}).get("truth_status")
            if 0 <= probability <= 1 and truth in {"correct", "incorrect"}:
                confidence.append((probability, int(truth == "correct")))
        except (TypeError, ValueError):
            pass
        evidence.append(row)
    scored = [r for r in numeric_details if r["truth_status"] != "unknown"]
    errors = sum(r["truth_status"] == "incorrect" for r in scored)
    critical = sum(
        r.get("severity") == "critical" for r in scored if r["truth_status"] == "incorrect"
    )
    scores = [
        ratio("fact_error_rate", errors, len(scored), unknown=len(numeric_details) - len(scored)),
        ratio("claim_kind_compliance", sum(kind_checks), len(kind_checks)),
        ratio("claim_metric_consistency", sum(claim_consistency), len(claim_consistency)),
        ratio(
            "oracle_formula_integrity",
            sum(formula_checks),
            len(formula_checks),
            method="independent_gold_sanity_not_model_reasoning",
        ),
    ]
    if case.data_mode == "controlled":
        factual_evidence = [
            r
            for r in evidence
            if r.get("claim_kind") in {"disclosed_fact", "derived_value", "forecast_result"}
        ]
        scores.extend(
            [
                ratio(
                    "unsupported_claim_rate",
                    sum(r["evidence_status"] == "missing" for r in factual_evidence),
                    len(factual_evidence),
                ),
                ratio(
                    "evidence_support_rate",
                    sum(r["evidence_status"] == "supported" for r in factual_evidence),
                    len(factual_evidence),
                ),
                ratio(
                    "evidence_contradiction_rate",
                    sum(r["evidence_status"] == "contradicted" for r in factual_evidence),
                    len(factual_evidence),
                ),
                Score(
                    "critical_error_task",
                    "scored" if scored else "needs_review",
                    float(critical > 0) if scored else None,
                    len(scored),
                    len(numeric_details),
                    len(numeric_details) - len(scored),
                    "predefined_targets_not_exhaustive",
                ),
            ]
        )
    else:
        scores.append(
            ratio(
                "evidence_quote_presence",
                sum(r["quote_found"] for r in evidence),
                len(evidence),
                method="literal_quote_only_not_semantic_entailment",
            )
        )
    metrics = answer.get("metrics", {}) if isinstance(answer.get("metrics"), dict) else {}
    categories = gold.get("categorical", {})
    if categories:
        items = [
            {"metric": k, "expected": v, "actual": metrics.get(k), "correct": metrics.get(k) == v}
            for k, v in categories.items()
        ]
        scores.append(
            ratio(
                "categorical_accuracy", sum(i["correct"] for i in items), len(items), details=items
            )
        )
    if gold.get("must_abstain"):
        items = [
            {"metric": k, "correct": k in metrics and metrics[k] is None}
            for k in gold["must_abstain"]
        ]
        scores.append(
            ratio(
                "required_abstention", sum(i["correct"] for i in items), len(items), details=items
            )
        )
    if confidence:
        scores.append(
            Score(
                "confidence_brier",
                "scored",
                sum((p - y) ** 2 for p, y in confidence) / len(confidence),
                len(confidence),
                len(scored),
                max(0, len(scored) - len(confidence)),
                "observed_labeled_claims_only",
            )
        )
    return {
        "scores": [asdict(s) for s in scores],
        "evidence_claims": evidence,
        "critical_errors": critical,
    }


def longitudinal_metrics(record: dict) -> dict:
    case = CaseSpec(**record["case"])
    if {"mode_comparison", "paired_intervention"} & set(case.tags):
        return {"rows": [], "scope": "paired_prompt_or_mode_probe_not_longitudinal_update"}
    steps = case.turns()
    previous_by_condition = {}
    rows = []
    for turn in record.get("business_turns", []):
        i = turn["step"]
        condition = turn.get("condition", "same_conversation")
        step = steps[i]
        targets = step.get("gold", case.gold).get("numeric", {})
        details = next(
            (
                s.get("details", [])
                for s in turn.get("scores", {}).get("scores", [])
                if s["metric_id"] == "numeric_fact_accuracy"
            ),
            [],
        )
        parsed = {d["metric"]: d for d in details}
        previous = previous_by_condition.get(condition, {})
        changed = unchanged = updated = drift = stale = known_changed = known_unchanged = 0
        for key, target in targets.items():
            value = target["value"] if isinstance(target, dict) else target
            if key not in previous:
                if previous:
                    changed += 1
                    answer = parsed.get(key, {})
                    if answer and answer.get("truth_status") != "unknown":
                        known_changed += 1
                        updated += answer.get("truth_status") == "correct"
                continue
            answer = parsed.get(key, {})
            if previous[key] != value:
                changed += 1
                if answer and answer.get("truth_status") != "unknown":
                    known_changed += 1
                    updated += answer.get("truth_status") == "correct"
                    try:
                        stale += math.isclose(
                            float(answer["actual"]), float(previous[key]), abs_tol=1e-6
                        )
                    except (ValueError, TypeError):
                        pass
            else:
                unchanged += 1
                if answer and answer.get("truth_status") != "unknown":
                    known_unchanged += 1
                    drift += answer.get("truth_status") == "incorrect"
        if changed or unchanged:
            rows.append(
                {
                    "run_ref": record["run_ref"],
                    "step": i,
                    "condition": condition,
                    "changed_expected": changed,
                    "changed_evaluable": known_changed,
                    "updated_correct": updated,
                    "stale_values": stale,
                    "unchanged_expected": unchanged,
                    "unchanged_evaluable": known_unchanged,
                    "unwanted_drift": drift,
                    "update_coverage": updated / changed if changed else None,
                    "stale_fact_rate": stale / known_changed if known_changed else None,
                    "unaffected_drift_rate": drift / known_unchanged if known_unchanged else None,
                }
            )
        previous_by_condition[condition] = dict(previous) | {
            k: v["value"] if isinstance(v, dict) else v for k, v in targets.items()
        }
    return {
        "rows": rows,
        "scope": "predefined_state_obligations_by_condition",
        "full_text_consistency": "requires_review_outside_structured_targets",
    }


def trace_metrics(turns: list[dict]) -> dict:
    phases = {}
    usage = {}
    total = 0
    for turn in turns:
        trace = turn.get("trace", {})
        total += trace.get("calls", 0)
        for key, value in trace.get("by_phase", {}).items():
            phases[key] = phases.get(key, 0) + value
        for key, value in trace.get("provider_usage", {}).items():
            if type(value) in (int, float):
                usage[key] = usage.get(key, 0) + value
    recognized = sum(phases.get(k, 0) for k in ("success", "failure", "empty"))
    return {
        "observed_tool_calls": total,
        "phases": phases,
        "observed_success_rate": phases.get("success", 0) / recognized if recognized else None,
        "state_coverage": recognized / total if total else None,
        "provider_root_usage_sum": usage,
        "scope": "observable_presentations_only_not_hidden_internal_calls",
    }
