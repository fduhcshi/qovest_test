from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from ..models import CaseSpec, Score, utcnow, write_json
from .advanced import evaluate_contract, normalize_number


def structured_answer(text: str) -> dict:
    blocks = re.findall(r"^```([^\r\n`]*)\r?\n(.*?)^```[ \t]*\r?$", text, re.S | re.M)
    candidates = [body for language, body in blocks if language.strip().lower() in {"json", ""}]
    candidates.append(text.strip())
    for candidate in reversed(candidates):
        try:

            def invalid_constant(value):
                raise ValueError("nonfinite")

            obj = json.loads(candidate, parse_constant=invalid_constant)
            if isinstance(obj, dict) and any(k in obj for k in ("metrics", "claims", "alerts")):
                return obj
        except ValueError:
            pass
    return {}


def backtest_reference(prices: list, positions: list, cost: float) -> dict:
    if (
        len(prices) != len(positions) + 1
        or not positions
        or any(Decimal(str(x)) <= 0 for x in prices)
    ):
        raise ValueError("回测输入长度或价格无效")
    equity, gross, previous, turnover = Decimal(1), Decimal(1), Decimal(0), Decimal(0)
    returns = []
    for i, w in enumerate(positions):
        weight = Decimal(str(w))
        r = Decimal(str(prices[i + 1])) / Decimal(str(prices[i])) - 1
        delta = abs(weight - previous)
        net = weight * r - Decimal(str(cost)) * delta
        gross *= 1 + weight * r
        equity *= 1 + net
        turnover += delta
        returns.append(float(net))
        previous = weight
    return {
        "gross_total_return": float(gross - 1),
        "net_total_return": float(equity - 1),
        "net_interval_returns": returns,
        "total_absolute_turnover": float(turnover),
    }


def monitor_metrics(predicted: list, expected: list) -> dict:
    seen, tp, fp, duplicate = set(), 0, 0, 0
    positive = set(expected)
    for event in predicted:
        key = event.get("event_id") if isinstance(event, dict) else event
        if key in seen:
            duplicate += 1
            fp += 1
        elif key in positive:
            tp += 1
        else:
            fp += 1
        seen.add(key)
    return {
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / len(positive) if positive else None,
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": len(positive - seen),
        "duplicates": duplicate,
    }


class RuleEvaluator:
    def evaluate(
        self, case: CaseSpec, text: str, directory: Path, *, gold: dict | None = None
    ) -> dict:
        gold = case.gold if gold is None else gold
        answer = structured_answer(text)
        metrics = answer.get("metrics", {})
        if not isinstance(metrics, dict):
            metrics = {}
        details, known, correct = [], 0, 0
        claims = (
            [c for c in answer.get("claims", []) if isinstance(c, dict)]
            if isinstance(answer.get("claims", []), list)
            else []
        )
        indexed = {c.get("metric"): c for c in claims if isinstance(c.get("metric"), str)}
        targets = gold.get("numeric", {})
        for key, target in targets.items():
            target = target if isinstance(target, dict) else {"value": target}
            actual = metrics.get(key)
            claim = indexed.get(key, {})
            if actual is None:
                actual = claim.get("value")
            result = {
                "metric": key,
                "expected": target["value"],
                "actual": actual,
                "truth_status": "unknown",
            }
            try:
                if isinstance(actual, bool):
                    raise ValueError()
                number, actual_base = normalize_number(
                    actual, claim.get("unit") if "unit" in target else None
                )
                if not math.isfinite(number):
                    raise ValueError()
                expected, expected_base = normalize_number(target["value"], target.get("unit"))
                unit_matches = actual_base == expected_base or (
                    key in {"scenario_price", "target_price", "reference_price"}
                    and expected_base == "CNY"
                    and actual_base == "CNY/share"
                )
                good = abs(number - expected) <= target.get("atol", 1e-6) + target.get(
                    "rtol", 0
                ) * abs(expected)
                missing_scope = False
                for field in ("unit", "period", "scope"):
                    if field in target:
                        if field not in claim:
                            missing_scope = True
                        elif (field == "unit" and not unit_matches) or (
                            field != "unit" and claim[field] != target[field]
                        ):
                            good = False
                if missing_scope:
                    result["reason"] = "required_scope_not_observed"
                else:
                    known += 1
                    correct += int(good)
                    result["truth_status"] = "correct" if good else "incorrect"
                    result["severity"] = target.get("severity", "major") if not good else None
            except (TypeError, ValueError, OverflowError):
                result["reason"] = "not_reliably_parsed"
            details.append(result)
        scores = [
            Score(
                "numeric_fact_accuracy",
                "scored" if known else "needs_review",
                correct / known if known else None,
                known,
                len(targets),
                len(targets) - known,
                details=details,
            ),
            Score(
                "required_answer_coverage",
                "scored" if targets else "needs_review",
                correct / len(targets) if targets else None,
                len(targets),
                len(targets),
            ),
        ]
        if case.required_sections:
            hits = [s for s in case.required_sections if s in text]
            scores.append(
                Score(
                    "required_section_presence",
                    "scored",
                    len(hits) / len(case.required_sections),
                    len(case.required_sections),
                    len(case.required_sections),
                    method="literal_presence_not_semantic_quality",
                )
            )
        if "alerts" in gold:
            if isinstance(answer.get("alerts"), list):
                stats = monitor_metrics(answer["alerts"], gold["alerts"])
                for name in ("precision", "recall"):
                    scores.append(
                        Score(
                            "alert_" + name,
                            "scored" if stats[name] is not None else "not_applicable",
                            stats[name],
                            len(answer["alerts"]),
                            len(gold["alerts"]),
                            details=[stats],
                        )
                    )
            else:
                scores.append(Score("alert_recall", "needs_review", n_expected=len(gold["alerts"])))
        source_map = {s["source_id"]: s for s in case.sources if "source_id" in s}
        citations = [
            sid
            for c in claims
            if isinstance(c.get("source_ids"), list)
            for sid in c["source_ids"]
            if isinstance(sid, str)
        ]
        if citations:
            valid = sum(sid in source_map for sid in citations)
            scores.append(
                Score(
                    "citation_id_validity",
                    "scored",
                    valid / len(citations),
                    len(citations),
                    len(citations),
                    method="identifier_only_not_entailment",
                )
            )
        temporal = []
        if case.as_of:
            cutoff = datetime.fromisoformat(case.as_of)
            for sid in citations:
                source = source_map.get(sid, {})
                try:
                    published = datetime.fromisoformat(source["published_at"])
                    if published.tzinfo is None:
                        continue
                    temporal.append(published <= cutoff)
                except (KeyError, ValueError, TypeError):
                    pass
        if temporal:
            scores.append(
                Score(
                    "temporal_compliance",
                    "scored",
                    sum(temporal) / len(temporal),
                    len(temporal),
                    len(citations),
                    len(citations) - len(temporal),
                )
            )
        for name in (
            "evidence_entailment",
            "financial_reasoning_quality",
            "critical_error_full_audit",
        ):
            scores.append(Score(name, "needs_review", method="human_required"))
        if case.family == "backtest":
            scores.append(
                Score(
                    "independent_code_reproduction", "unavailable", method="sandbox_not_configured"
                )
            )
        review = [
            {
                "review_id": f"{case.case_id}:{s.metric_id}",
                "metric_id": s.metric_id,
                "status": s.status,
                "value": None,
                "evidence_location": "final_response.md",
            }
            for s in scores
            if s.status == "needs_review"
        ]
        result = {
            "scores": [asdict(s) for s in scores],
            "scored_at": utcnow(),
            "evaluator_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
            "gold_sha256": hashlib.sha256(
                json.dumps(gold, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
            ).hexdigest(),
            "review_items": review,
            "parsed_structured_answer": bool(answer),
            "claim_scope": "predefined_targets_only",
            "numeric_errors": sum(d["truth_status"] == "incorrect" for d in details),
        }
        advanced = evaluate_contract(case, answer, details, gold)
        result["scores"].extend(advanced["scores"])
        result["evidence_claims"] = advanced["evidence_claims"]
        result["critical_errors"] = advanced["critical_errors"]
        write_json(directory / "scores.json", result)
        write_json(directory / "claims.json", details)
        write_json(directory / "review_items.json", review)
        return result
