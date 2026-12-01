"""Licensed, group-separated synthetic training tasks and explicit action masks."""

import hashlib
import json
import random
from pathlib import Path

from ..models import atomic_write, write_json


def build_data(directory: Path, seed=42):
    rows = []
    rng = random.Random(seed)
    for i in range(90):
        revenue = rng.randrange(500, 2000)
        margin = rng.choice([0.2, 0.25, 0.3, 0.35])
        expense = rng.randrange(50, 100)
        tax = 0.25
        answer = (revenue * margin - expense) * (1 - tax)
        split = "train" if i < 60 else "dev" if i < 75 else "heldout"
        prompt = f"独立训练公司TR-{i:03}收入{revenue}、毛利率{margin}、费用{expense}、税率{tax}。净利润是多少？只输出一个数值。"
        rows.append(
            {
                "group_id": f"TR-{i:03}",
                "split": split,
                "license": "self_authored",
                "review_status": "oracle_verified",
                "source": "independent_synthetic",
                "prompt": prompt,
                "target": str(round(answer, 8)),
                "chosen": str(round(answer, 8)),
                "rejected": str(round(answer + 10, 8)),
                "expected_number": answer,
            }
        )
    directory.mkdir(parents=True, exist_ok=True)
    for split in ("train", "dev", "heldout"):
        atomic_write(
            directory / f"{split}.jsonl",
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows if r["split"] == split),
            private=True,
        )
    manifest = {
        "counts": {s: sum(r["split"] == s for r in rows) for s in ("train", "dev", "heldout")},
        "seed": seed,
        "platform_outputs_used": False,
        "evaluation_cases_used": False,
        "purpose": "trainer smoke and independent development; no platform improvement claim",
        "hashes": {
            s: hashlib.sha256((directory / f"{s}.jsonl").read_bytes()).hexdigest()
            for s in ("train", "dev", "heldout")
        },
    }
    write_json(directory / "manifest.json", manifest)
    return manifest


def load_training(path: Path):
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    if not rows:
        raise ValueError("empty_training_data")
    for row in rows:
        if (
            row.get("split") != "train"
            or row.get("license") != "self_authored"
            or row.get("source") != "independent_synthetic"
            or row.get("review_status") != "oracle_verified"
        ):
            raise ValueError("unlicensed_or_evaluation_training_data")
    return rows


def action_tokens(tokenizer, prompt, response, max_length):
    prefix = tokenizer.encode(prompt + "\nAnswer:", add_special_tokens=True)
    action = tokenizer.encode(response, add_special_tokens=False)
    if tokenizer.eos_token_id is not None:
        action += [tokenizer.eos_token_id]
    if len(prefix) + len(action) > max_length or not action or not prefix:
        raise ValueError("sequence_limit_or_empty_action")
    return prefix + action, [-100] * len(prefix) + action
