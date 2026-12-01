import json
from pathlib import Path

from ..models import EvalError, write_json
from ..repository import Repository


def review_items(directory: Path) -> list[dict]:
    items = []
    for r in Repository(directory).runs():
        for turn in r.get("business_turns", []):
            for item in turn.get("scores", {}).get("review_items", []):
                items.append(
                    dict(
                        item,
                        run_ref=r["run_ref"],
                        step=turn["step"],
                        review_key=f"{r['run_ref']}:{turn['step']}:{item['metric_id']}",
                        evidence_location=f"cases/{r['run_ref']}/turns/business-{turn['step']:03}/final_response.md",
                        artifact_manifest=f"cases/{r['run_ref']}/artifacts/manifest.json",
                        rubric="0=严重不满足,1=较差,2=部分满足,3=基本满足,4=充分满足；无法判断保留null",
                        rationale="",
                        reviewer="anonymous",
                    )
                )
        for item in r.get("evaluation", {}).get("review_items", []):
            items.append(
                dict(
                    item,
                    run_ref=r["run_ref"],
                    step="final",
                    review_key=f"{r['run_ref']}:final:{item['metric_id']}",
                    evidence_location=f"cases/{r['run_ref']}/final_response.md",
                    artifact_manifest=f"cases/{r['run_ref']}/artifacts/manifest.json",
                    rubric="审阅最终回答及完整交付正文；0至4分，无法判断保留null",
                    rationale="",
                    reviewer="anonymous",
                )
            )
    return items


def export_reviews(directory: Path, path: Path) -> int:
    items = review_items(directory)
    records = {r["run_ref"]: r for r in Repository(directory).runs()}
    for item in items:
        record = records[item["run_ref"]]
        case = record["case"]
        step = case.get("steps", [])
        current = step[item["step"]] if isinstance(item["step"], int) and step else case
        item["registered_sources"] = [
            {k: s.get(k) for k in ("source_id", "published_at", "url", "sha256")}
            | {"excerpt": s.get("text", "")[:300]}
            for s in current.get("sources", case.get("sources", []))
        ]
        item["input_location"] = f"cases/{record['run_ref']}/lifecycle.json (case/steps)"
        item["gold_scope"] = (
            "predefined slots only; original task material and full deliverable required for semantic review"
        )
    write_json(path, {"schema_version": "1.0", "items": items})
    from ..models import atomic_write

    atomic_write(
        path.with_suffix(".jsonl"),
        "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items),
        private=True,
    )
    return len(items)


def import_reviews(directory: Path, path: Path) -> int:
    payload = json.loads(path.read_text())
    keys = {i["review_key"] for i in review_items(directory)}
    seen = set()
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise EvalError("review_invalid", "复核文件必须包含 items 列表")
    items = payload.get("items", [])
    for item in items:
        if not isinstance(item, dict):
            raise EvalError("review_invalid", "复核条目必须为对象")
        key = item.get("review_key")
        if key not in keys or key in seen:
            raise EvalError("review_invalid", "复核键不存在或重复")
        seen.add(key)
        value = item.get("value")
        if value is not None and (
            type(value) not in {float, int} or not 0 <= value <= 4 or not item.get("rationale")
        ):
            raise EvalError("review_invalid", "复核分数需为0至4且必须写明理由")
    # Keep human labels separate from deterministic scores.
    target = directory / "reviews.accepted.json"
    previous = json.loads(target.read_text()).get("items", []) if target.exists() else []
    merged = {i["review_key"]: i for i in previous}
    merged.update({i["review_key"]: i for i in items})
    repo = Repository(directory)
    with repo.worker_lock():
        write_json(target, {"schema_version": "1.0", "items": list(merged.values())})
        for r in repo.runs():
            final_keys = {
                f"{r['run_ref']}:final:{i['metric_id']}"
                for i in r.get("evaluation", {}).get("review_items", [])
            }
            completed = sum(merged.get(k, {}).get("value") is not None for k in final_keys)
            r["human_review"] = {"final_required": len(final_keys), "final_completed": completed}
            if final_keys:
                r["evaluation_status"] = (
                    "human_reviewed" if completed == len(final_keys) else "needs_review"
                )
            repo.put(r)
    return sum(i.get("value") is not None for i in items)
