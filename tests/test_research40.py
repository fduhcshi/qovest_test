import json
import threading

import pytest

from qovest_eval.datasets.research40 import generate_research40
from qovest_eval.evaluation.advanced import calculate, normalize_number
from qovest_eval.evaluation.backtest import compare_output, reference
from qovest_eval.evaluation.rules import RuleEvaluator
from qovest_eval.evaluation.sources import allowed_public_url
from qovest_eval.models import CaseSpec
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.training.data import action_tokens, build_data, load_training


def test_forty_contracts_and_gold_oracles():
    cases = generate_research40("2026-11-10T17:00:00+08:00")
    assert len(cases) == 40
    assert {
        f: sum(c.family == f for c in cases) for f in ["report", "backtest", "monitor", "futures"]
    } == dict.fromkeys(["report", "backtest", "monitor", "futures"], 10)
    assert sum(len(c.turns()) for c in cases) == 76
    for c in cases:
        assert not c.training_allowed and c.split == "heldout"
        if c.evaluation_contract.get("backtest_input"):
            expected = reference(c.evaluation_contract["backtest_input"])
            assert compare_output(expected, expected)["passed"]
            for k, v in c.gold["numeric"].items():
                assert expected[k] == pytest.approx(v)
    memory = next(c for c in cases if c.case_id == "report-04")
    assert len(memory.steps) == 30
    assert {s["condition"] for s in memory.steps} == {
        "same_conversation",
        "new_conversation_same_workspace",
        "fresh_full_history",
        "latest_only",
        "structured_state",
    }
    assert not any('"gold"' in s["prompt"] for s in memory.steps)


def test_formula_and_unit_guard():
    assert calculate("(r*m-e)*(1-t)", dict(r=1200, m=0.3, e=160, t=0.25)) == 150
    with pytest.raises(ValueError):
        calculate('__import__("os")', {})
    assert normalize_number("20%", "ratio") == (0.2, "ratio")
    assert normalize_number(1, "亿元") == (1e8, "CNY")
    with pytest.raises(ValueError):
        normalize_number(float("nan"), "CNY")


def test_contract_missing_categorical_and_hostile_output(tmp_path):
    c = CaseSpec(
        "test",
        "futures",
        "test",
        gold={"must_abstain": ["price"], "categorical": {"continuous": "index"}},
    )
    text = json.dumps(
        {
            "metrics": {"price": None, "continuous": "index"},
            "claims": [{"metric": [], "source_ids": [{}]}],
        }
    )
    result = RuleEvaluator().evaluate(c, text, tmp_path)
    scores = {s["metric_id"]: s for s in result["scores"]}
    assert scores["required_abstention"]["value"] == scores["categorical_accuracy"]["value"] == 1
    assert not allowed_public_url("https://www.microsoft.com:bad/path")
    assert not allowed_public_url("https://localhost/internal")
    assert not allowed_public_url("https://microsoft.com.evil.invalid")


@pytest.mark.parametrize("failures, expected", [(0, 1), (1, 2), (10, 3)])
def test_retry_only_failed_attempts_preserves_all_evidence(settings, cases, failures, expected):
    settings.config["run"].update(max_attempts=3)
    c = RunCoordinator(settings, None, fixture=True)
    calls = []

    def execute(ref):
        calls.append(ref)
        r = c.repo.get(ref)
        r.update(
            status="execution_failed" if len(calls) <= failures else "execution_completed",
            error_code="provider_task_failed",
            evaluation={"scores": []},
            evaluation_status="rule_scored",
        )
        c.repo.put(r)

    c._case = execute
    directory = c.execute(cases[:1], experiment_id=f"retry-{failures}")
    records = Repository(directory).runs()
    assert len(calls) == len(records) == expected
    assert [r["attempt"] for r in records] == list(range(1, expected + 1))
    assert all(r["status"] == "execution_failed" for r in records[:-1])


def test_remote_unknown_blocks_next_batch(settings, cases):
    settings.config["run"].update(max_attempts=3, max_cases=40, max_active_jobs="all")
    c = RunCoordinator(settings, None, fixture=True)
    calls = []
    lock = threading.Lock()
    inputs = [CaseSpec(f"b{i:02}", "report", "test") for i in range(20)]

    def execute(ref):
        with lock:
            calls.append(ref)
        r = c.repo.get(ref)
        r.update(status="terminal_unknown", error_code="submit_unknown")
        c.repo.put(r)

    c._case = execute
    directory = c.execute(inputs, experiment_id="unknown-blocks")
    assert len(calls) == 10
    assert sum(r["status"] == "planned" for r in Repository(directory).runs()) == 10


def test_training_splits_masks_no_eval_leak(tmp_path):
    build_data(tmp_path)
    rows = load_training(tmp_path / "train.jsonl")
    assert len(rows) == 60
    with pytest.raises(ValueError):
        load_training(tmp_path / "heldout.jsonl")
    groups = []
    for split in ("train", "dev", "heldout"):
        groups.append(
            {
                json.loads(line)["group_id"]
                for line in (tmp_path / f"{split}.jsonl").read_text().splitlines()
            }
        )
    assert not groups[0] & groups[1] and not groups[0] & groups[2]

    class Tokenizer:
        eos_token_id = 0

        def encode(self, text, add_special_tokens):
            return list(range(1, len(text) + 1))

    ids, labels = action_tokens(Tokenizer(), "prompt", "answer", 100)
    assert labels[-1] == 0 and labels[:14] == [-100] * 14 and len(ids) == len(labels)
