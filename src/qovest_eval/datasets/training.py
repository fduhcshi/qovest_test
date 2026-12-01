import json
from datetime import datetime
from pathlib import Path

from ..models import CaseSpec, EvalError, atomic_write


def export_training(cases: list[CaseSpec], path: Path, split="train") -> int:
    if split != "train":
        raise EvalError("training_split_forbidden", "训练导出只允许 train，不能导出持出评测集")
    eligible = [c for c in cases if c.split == split]
    rows = []
    for c in eligible:
        sources = c.sources + [s for step in c.steps for s in step.get("sources", [])]
        if not c.training_allowed or any(s.get("license") != "self_authored" for s in sources):
            raise EvalError(
                "training_license_missing", "训练样本需显式授权与可用来源；平台轨迹默认不导出"
            )
        for index, step in enumerate(c.turns()):
            cutoff = step.get("as_of", c.as_of)
            if cutoff:
                for source in step.get("sources", c.sources):
                    published = source.get("published_at")
                    if (
                        not published
                        or datetime.fromisoformat(published).tzinfo is None
                        or datetime.fromisoformat(published) > datetime.fromisoformat(cutoff)
                    ):
                        raise EvalError(
                            "training_future_evidence", "训练轮次来源缺少有效时点或包含未来资料"
                        )
            # A task manifest for independently generated and reviewed training data, not a gold-answer leak.
            rows.append(
                {
                    "case_id": c.case_id,
                    "step": index,
                    "split": "train",
                    "input": step["prompt"],
                    "source_ids": [s["source_id"] for s in step.get("sources", c.sources)],
                    "target": None,
                    "status": "requires_independent_target_and_review",
                    "loss_policy": {
                        "environment_observations": 0,
                        "future_evidence": 0,
                        "accepted_model_actions": 1,
                    },
                }
            )
    atomic_write(
        path, "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), private=True
    )
    return len(rows)
