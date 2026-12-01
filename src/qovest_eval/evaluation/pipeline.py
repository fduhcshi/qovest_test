"""Post-run business acceptance and algorithm diagnostics, without new model calls."""

from __future__ import annotations

import ast
import csv
import json
import math
from pathlib import Path

from ..models import CaseSpec, write_json
from .advanced import longitudinal_metrics, trace_metrics
from .backtest import evaluate_generated_code
from .rules import structured_answer
from .sources import SourceAuditor


def artifact_validation(directory: Path) -> dict:
    path = directory / "manifest.json"
    manifest = json.loads(path.read_text()) if path.exists() else {"artifacts": []}
    results = []
    for item in manifest["artifacts"]:
        row = {
            "name": item.get("name"),
            "status": item.get("status"),
            "integrity": item.get("integrity"),
            "parsed": False,
        }
        if item.get("status") != "retrieved" or not item.get("local_file"):
            results.append(row)
            continue
        p = (directory / item["local_file"]).resolve()
        if not p.is_relative_to(directory.resolve()):
            row["reason"] = "unsafe_local_path"
            results.append(row)
            continue
        try:
            text = p.read_text()
            row["bytes"] = p.stat().st_size
            if p.suffix == ".py":
                tree = ast.parse(text)
                imports = [
                    n.names[0].name if isinstance(n, ast.Import) else n.module
                    for n in ast.walk(tree)
                    if isinstance(n, (ast.Import, ast.ImportFrom))
                ]
                row.update(
                    parsed=True,
                    imports=imports,
                    static_network_or_process_imports=[
                        m
                        for m in imports
                        if m
                        and m.split(".")[0]
                        in {"socket", "requests", "httpx", "urllib", "subprocess"}
                    ],
                    static_analysis_scope="hints_not_execution_or_causality_proof",
                )
            elif p.suffix == ".json":
                json.loads(text)
                row["parsed"] = True
            elif p.suffix == ".csv":
                reader = csv.DictReader(text.splitlines())
                count = 0
                for _ in reader:
                    count += 1
                    if count > 1000000:
                        raise ValueError("csv_size_limit")
                row.update(parsed=True, columns=reader.fieldnames, rows=count)
            elif p.suffix in {".md", ".txt"}:
                row.update(parsed=bool(text.strip()), characters=len(text))
            else:
                row["reason"] = "format_not_supported"
        except (OSError, UnicodeError, ValueError, SyntaxError) as error:
            row["reason"] = type(error).__name__
        results.append(row)
    result = {
        "artifacts": results,
        "retrieved": sum(r["status"] == "retrieved" for r in results),
        "parse_passes": sum(r["parsed"] for r in results),
        "hash_mismatches": sum(r.get("integrity") == "hash_mismatch" for r in results),
    }
    write_json(directory / "validation.json", result)
    return result


def cross_artifact_consistency(record, directory):
    texts = [("answer", record["business_turns"][-1]["text"])]
    path = directory / "artifacts/manifest.json"
    if path.exists():
        for item in json.loads(path.read_text())["artifacts"]:
            if item.get("status") == "retrieved" and item.get("local_file", "").endswith(
                (".md", ".json")
            ):
                texts.append(
                    (item["local_file"], (directory / "artifacts" / item["local_file"]).read_text())
                )
    values = {}
    checks = []
    for name, text in texts:
        answer = structured_answer(text)
        for key, value in (
            answer.get("metrics", {}).items() if isinstance(answer.get("metrics"), dict) else []
        ):
            if type(value) not in (int, float) or not math.isfinite(value):
                continue
            if key in values:
                old = values[key]
                checks.append(
                    {
                        "metric": key,
                        "left": old[0],
                        "right": name,
                        "left_value": old[1],
                        "right_value": value,
                        "consistent": math.isclose(old[1], value, abs_tol=1e-6, rel_tol=1e-7),
                    }
                )
            else:
                values[key] = (name, value)
    return {
        "checks": checks,
        "value": sum(c["consistent"] for c in checks) / len(checks) if checks else None,
        "n_evaluated": len(checks),
        "scope": "common_structured_numeric_fields_only",
    }


def finalize_evaluation(
    record: dict, directory: Path, config: dict, *, online_sources=True
) -> dict:
    case = CaseSpec(**record["case"])
    evidence = {
        "artifacts": artifact_validation(directory / "artifacts"),
        "longitudinal": longitudinal_metrics(record),
        "trace": trace_metrics(record.get("business_turns", [])),
        "cross_artifact": cross_artifact_consistency(record, directory),
    }
    if case.family == "backtest":
        evidence["backtest"] = evaluate_generated_code(
            case, directory / "artifacts", config["backtest"], directory / "verification"
        )
    if online_sources:
        text = record["business_turns"][-1]["text"]
        evidence["sources"] = SourceAuditor().audit(case, text, directory / "source-evidence")
    else:
        saved = directory / "source-evidence/manifest.json"
        evidence["sources"] = json.loads(saved.read_text()) if saved.exists() else []
    # Manual queue is a real, fully specified measurement step; absent labels remain absent.
    evidence["rubric"] = {
        "version": case.rubric_id,
        "semantic_review_required": True,
        "anchors": {
            "0": "核心判断与证据冲突",
            "1": "主要结论缺乏支持",
            "2": "部分支持但有重要跳步",
            "3": "主要链路有据且披露限制",
            "4": "支持链完整且处理反证与稳健性",
        },
        "dimensions": [
            "argument_support",
            "financial_assumptions",
            "material_omissions",
            "risk_specificity",
        ],
        "automatic_scope": "typed_targets_and_observable_execution_only",
    }
    write_json(directory / "evaluation-bundle.json", evidence)
    return evidence


def apply_verification(record, directory, config, *, online_sources):
    record["verification"] = finalize_evaluation(
        record, directory, config, online_sources=online_sources
    )
    verification = record["verification"].get("backtest", {})
    if verification:
        evaluated = verification["status"] in {
            "verified",
            "mismatch",
            "execution_failed",
            "insufficient_delivery",
            "invalid_output",
            "timeout",
        }
        for score in record["evaluation"]["scores"]:
            if score["metric_id"] == "independent_code_reproduction":
                score.update(
                    status="scored" if evaluated else "unavailable",
                    value=float(verification.get("passed", False)) if evaluated else None,
                    n_evaluated=int(evaluated),
                    n_expected=1,
                    n_unknown=int(not evaluated),
                    method="sandbox_execution_or_explicit_delivery_failure",
                )
    write_json(directory / "scores.json", record["evaluation"])
