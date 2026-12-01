import json
import os
import subprocess
import sys
from dataclasses import replace

import httpx
import pytest

from qovest_eval.collection.artifacts import ArtifactCollector
from qovest_eval.collection.events import EventCollector, assistant_after
from qovest_eval.datasets.loaders import generate_live_cases
from qovest_eval.datasets.training import export_training
from qovest_eval.evaluation.ledger import Fact, FactLedger
from qovest_eval.evaluation.review import export_reviews, import_reviews
from qovest_eval.evaluation.rules import RuleEvaluator, backtest_reference, monitor_metrics
from qovest_eval.evaluation.statistics import paired_bootstrap
from qovest_eval.integrations.fixture import FixtureBackend, fixture_factory
from qovest_eval.integrations.protocol import SSEParser
from qovest_eval.integrations.qovest_client import QovestClient
from qovest_eval.models import CaseSpec, EvalError, atomic_write, select_mode
from qovest_eval.reporting.builder import build_site, csv_text, summarize
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.security import Redactor, configure_logger
from qovest_eval.settings import ROOT, Secrets, load_settings


def coordinator(settings):
    c = RunCoordinator(settings, None, fixture=True)
    c.factory = fixture_factory(settings, c.redactor, ROOT / "examples/traces/fixtures.json")
    return c


def test_default_optional_config_equivalence():
    assert load_settings().config == load_settings("configs/default.yaml").config


@pytest.mark.parametrize(
    "patch", [{"run": {"unknown": 1}}, {"run": {"max_cases": "4"}}, {"run": {"max_cases": False}}]
)
def test_invalid_config_types(patch):
    with pytest.raises(ValueError):
        load_settings(overrides=patch)


@pytest.mark.parametrize(
    "patch",
    [
        {"run": {"max_cases": 0}},
        {"run": {"selected_mode": "turbo"}},
        {"monitoring": {"native_scheduler_enabled": True}},
        {"run": {"max_attempts": 4}},
    ],
)
def test_unsupported_config_is_not_silently_enabled(patch):
    with pytest.raises(ValueError):
        load_settings(overrides=patch)


def test_bad_config_path():
    with pytest.raises(OSError):
        load_settings("missing-config.yaml")


def test_config_env_precedence_and_no_shell_execution(tmp_path, monkeypatch):
    (tmp_path / "configs").mkdir()
    (tmp_path / "configs/default.yaml").write_text((ROOT / "configs/default.yaml").read_text())
    (tmp_path / ".env").write_text(
        "API_BASE_URL=https://ignored.invalid\nAPI_COOKIE='fake=$(touch NEVER)'\n"
    )
    monkeypatch.setenv("API_BASE_URL", "https://selected.invalid")
    s = load_settings(root=tmp_path)
    assert s.secrets.base_url == "https://selected.invalid"
    assert "$(touch NEVER)" in s.secrets.cookie
    assert "selected" not in repr(s.secrets)
    assert not (tmp_path / "NEVER").exists()


def test_mode_routing_and_override(cases):
    assert [select_mode(c) for c in cases] == ["deep", "deep", "light", "standard", "deep"]
    assert select_mode(cases[0], "light") == "light"
    assert (
        select_mode(replace(cases[3], steps=[{"prompt": "initial"}, {"prompt": "update"}]))
        == "deep"
    )


def test_sse_every_byte_utf8_crlf_and_multiline():
    parser = SSEParser()
    raw = ': heartbeat\r\ndata: {"type":"text-delta",\r\ndata: "delta":"中文"}\r\n\r\ndata: [DONE]'.encode()
    events = []
    for b in raw:
        events += parser.feed(bytes([b]))
    events += parser.feed(b"", final=True)
    assert events == [{"type": "text-delta", "delta": "中文"}, {"type": "stream-done"}]


def test_sse_bad_and_oversized():
    with pytest.raises(EvalError):
        SSEParser().feed(b"data: not-json\n\n")
    with pytest.raises(EvalError):
        SSEParser(10).feed(b"x" * 11)


def test_secret_redaction_and_no_numeric_corruption(tmp_path):
    redactor = Redactor(["fake=very-long-sensitive-value"])
    assert "very-long-sensitive-value" not in redactor.text("URL?x=very-long-sensitive-value")
    assert redactor.text("profit=15810861886.32") == "profit=15810861886.32"
    logger = configure_logger(tmp_path / "safe.log", redactor)
    logger.error("token=%s", "very-long-sensitive-value")
    assert "very-long-sensitive-value" not in (tmp_path / "safe.log").read_text()
    assert redactor.clean({"authorization": "any", "inputTokens": 123}) == {
        "authorization": "[REDACTED]",
        "inputTokens": 123,
    }


def test_credentials_hot_reload_and_server_persistence(tmp_path, settings):
    path = tmp_path / "session.cookies"
    atomic_write(path, "session=first-synthetic-value", private=True)
    settings = replace(settings, secrets=Secrets("https://fixture.invalid", "", path, ""))
    requests = []

    def handle(request):
        requests.append(request.headers.get("cookie"))
        return httpx.Response(
            200,
            json={"code": 0, "data": {}},
            headers={"set-cookie": "session=server-synthetic-value; Path=/; Secure; HttpOnly"},
        )

    client = QovestClient(settings, Redactor(), transport=httpx.MockTransport(handle))
    client.check_auth()
    assert "server-synthetic-value" in path.read_text()
    atomic_write(path, "session=user-replaced-value", private=True)
    client.check_auth()
    assert requests == ["session=first-synthetic-value", "session=user-replaced-value"]
    assert path.stat().st_mode & 0o777 == 0o600
    client.close()


def test_missing_credentials_before_network(settings):
    seen = []
    s = replace(settings, secrets=Secrets("https://fixture.invalid", "", None, ""))
    client = QovestClient(s, Redactor(), transport=httpx.MockTransport(lambda r: seen.append(r)))
    with pytest.raises(EvalError, match="会话"):
        client.check_auth()
    assert not seen
    client.close()


def test_get_retries_but_post_is_once(settings):
    attempts = []

    def handle(request):
        attempts.append(request.method)
        return httpx.Response(503, json={})

    client = QovestClient(
        settings, Redactor(), transport=httpx.MockTransport(handle), sleep=lambda _: None
    )
    with pytest.raises(EvalError):
        client.check_auth()
    assert len(attempts) == 3
    with pytest.raises(EvalError):
        client.create_conversation("w")
    assert attempts == ["GET"] * 3 + ["POST"]
    client.close()


def test_auth_and_permission_not_retry_loop(settings):
    for code, expected in [(401, "auth_required"), (403, "access_denied")]:
        client = QovestClient(
            settings, Redactor(), transport=httpx.MockTransport(lambda r: httpx.Response(code))
        )
        with pytest.raises(EvalError) as error:
            client.check_auth()
        assert error.value.code == expected
        client.close()


def test_reference_backtest_cost_and_turnover():
    result = backtest_reference([100, 110, 99, 108.9, 108.9, 119.79], [0, 1, 1, 0, 1], 0.001)
    assert result["gross_total_return"] == pytest.approx(0.089)
    assert result["net_total_return"] == pytest.approx(0.0857142989)
    assert result["total_absolute_turnover"] == 3
    assert result["net_interval_returns"] == pytest.approx([0, -0.101, 0.1, -0.001, 0.099])


def test_monitor_duplicate_is_false_positive_and_empty_na():
    result = monitor_metrics(["a", "a", "c"], ["a", "b"])
    assert result["precision"] == pytest.approx(1 / 3) and result["recall"] == 0.5
    assert result["duplicates"] == 1
    assert monitor_metrics([], [])["precision"] is None


def test_rule_scope_unknown_incorrect_and_nonfinite(tmp_path):
    c = CaseSpec(
        "scope",
        "report",
        "test",
        gold={"numeric": {"eps": {"value": 2, "unit": "CNY", "period": "2026"}}},
    )
    evaluator = RuleEvaluator()
    result = evaluator.evaluate(c, json.dumps({"metrics": {"eps": 2}}), tmp_path)
    assert result["scores"][0]["value"] is None
    result = evaluator.evaluate(
        c,
        json.dumps({"claims": [{"metric": "eps", "value": 2, "unit": "USD", "period": "2026"}]}),
        tmp_path,
    )
    assert result["numeric_errors"] == 1
    result = evaluator.evaluate(c, '{"metrics":{"eps":NaN}}', tmp_path)
    assert result["scores"][0]["value"] is None


def test_citation_validity_is_not_entailment_and_future_rejected(tmp_path):
    c = CaseSpec(
        "time",
        "report",
        "test",
        as_of="2026-01-01T00:00:00+00:00",
        sources=[{"source_id": "future", "published_at": "2026-01-02T00:00:00+00:00"}],
    )
    result = RuleEvaluator().evaluate(
        c, '{"claims":[{"metric":"x","value":1,"source_ids":["future"]}]}', tmp_path
    )
    scores = {s["metric_id"]: s for s in result["scores"]}
    assert scores["citation_id_validity"]["value"] == 1
    assert scores["temporal_compliance"]["value"] == 0
    assert scores["evidence_entailment"]["status"] == "needs_review"


def test_events_dedupe_no_reasoning_and_assistant_matching(tmp_path):
    collector = EventCollector(tmp_path, Redactor())
    collector.begin_connection()
    collector.consume({"type": "reasoning-delta", "delta": "PRIVATE_SENTINEL"}, "c")
    tool = {
        "type": "data-tool-presentation",
        "data": {"toolCallId": "t", "toolKey": "calc", "phase": "success"},
    }
    collector.consume(tool, "c")
    collector.consume(tool, "c")
    collector.apply_message({"id": "a", "parts": [tool]}, "c")
    assert collector.save()["calls"] == 1
    assert not any("PRIVATE_SENTINEL" in p.read_text() for p in tmp_path.glob("*.json*"))
    assert (
        assistant_after(
            {
                "messages": [
                    {"id": "other", "role": "assistant"},
                    {"id": "u", "role": "user"},
                    {"id": "a", "role": "assistant"},
                ]
            },
            "u",
        )["id"]
        == "a"
    )


def test_artifact_integrity_and_path_validation(tmp_path):
    import hashlib

    body = "# 原文\n\n值 1.2300\n"

    def submit(prompt, index):
        return (
            "REPORT_BEGIN\n"
            + body
            + "REPORT_END\nSOURCE_SHA256: "
            + hashlib.sha256(body.encode()).hexdigest()
        )

    result = ArtifactCollector().collect(
        '<workspace-file path="report.md"/><workspace-file path="../../bad.py"/>',
        tmp_path,
        submit,
        2,
    )
    r = result["artifacts"][0]
    assert r["integrity"] == "provider_hash_matched"
    assert (tmp_path / r["local_file"]).read_text() == body
    assert result["artifacts"][1]["status"] == "blocked"


def test_claimed_only_not_retrieved_and_hash_mismatch(tmp_path):
    r = ArtifactCollector().collect('<workspace-file path="x.xlsx"/>', tmp_path, None, 1)
    assert r["status"] == "claimed_only"
    r = ArtifactCollector().collect(
        '<workspace-file path="x.md"/>',
        tmp_path,
        lambda p, i: "REPORT_BEGIN\nhello\nREPORT_END\nSOURCE_SHA256: " + "0" * 64,
        1,
    )
    assert r["artifacts"][0]["integrity"] == "hash_mismatch"


def test_budget_atomic_and_existing_intent_reused(tmp_path):
    repo = Repository(tmp_path)
    intent = {"id": "i", "run_ref": "r", "phase": "business", "message_id": "m"}
    assert repo.reserve(intent, 1) == intent
    assert repo.reserve(dict(intent, message_id="different"), 1)["message_id"] == "m"
    with pytest.raises(EvalError):
        repo.reserve(dict(intent, id="j"), 1)
    assert repo.message_count() == 1


def test_full_fixture_pipeline_with_episode_and_artifact(settings, cases):
    c = coordinator(settings)
    directory = c.execute(cases, experiment_id="e2e")
    repo = Repository(directory)
    rows = repo.runs()
    assert all(r["status"] == "execution_completed" for r in rows)
    assert repo.message_count() == 11
    assert rows[0]["artifact_status"] == "retrieved"
    assert rows[1]["evaluation"]["scores"][0]["value"] == 1
    assert rows[0]["business_turns"][0]["trace"]["calls"] == 3
    assert len(rows[-1]["business_turns"]) == 6
    assert rows[-1]["business_turns"][4]["scores"]["numeric_errors"] == 2
    assert rows[-1]["evaluation"]["numeric_errors"] == 0
    public = summarize(rows)
    assert public[-1]["all_turn_numeric_errors"] == 2
    assert json.loads((directory / "manifest.json").read_text())["trace_source"] == "fixture"
    assert not any(
        "PRIVATE_REASONING_MUST_NOT_PERSIST" in p.read_text() for p in directory.rglob("*.json*")
    )


def test_submit_accepted_but_connection_lost_is_not_duplicated(settings, cases):
    fixtures = json.loads((ROOT / "examples/traces/fixtures.json").read_text())
    backend = FixtureBackend(fixtures[cases[3].fixture])
    writes = []

    def handle(request):
        response = backend.handle(request)
        if request.method == "POST" and request.url.path.endswith("/messages"):
            writes.append(request)
            raise httpx.ReadTimeout("lost", request=request)
        return response

    c = RunCoordinator(settings, None, fixture=True)
    c.factory = lambda case: QovestClient(
        settings, c.redactor, transport=httpx.MockTransport(handle)
    )
    directory = c.execute([cases[3]], experiment_id="accepted-lost")
    assert Repository(directory).runs()[0]["status"] == "execution_completed"
    assert len(writes) == 1


def test_submission_unknown_stops_without_repost(settings, cases):
    fixtures = json.loads((ROOT / "examples/traces/fixtures.json").read_text())
    backend = FixtureBackend(fixtures[cases[3].fixture])
    writes = []

    def handle(request):
        if request.method == "POST" and request.url.path.endswith("/messages"):
            writes.append(request)
            raise httpx.ReadTimeout("lost", request=request)
        return backend.handle(request)

    c = RunCoordinator(settings, None, fixture=True)
    c.factory = lambda case: QovestClient(
        settings, c.redactor, transport=httpx.MockTransport(handle)
    )
    directory = c.execute([cases[3]], experiment_id="unknown-lost")
    assert Repository(directory).runs()[0]["status"] == "submit_unknown"
    assert len(writes) == 1


def test_large_generation_unique_no_answers():
    cases = [
        c
        for f in ("report", "backtest", "monitor", "futures")
        for c in generate_live_cases(f, 100, 42, "2026-11-10T00:00:00+08:00")
    ]
    assert len({c.case_id for c in cases}) == 400
    assert all(not c.gold and c.data_mode == "live" for c in cases)
    assert len([c for c in cases if len(c.steps) == 6]) == 100


def test_training_guard_no_heldout_no_unauthorized(tmp_path, cases):
    with pytest.raises(EvalError):
        export_training(cases, tmp_path / "x", "heldout")
    bad = replace(cases[0], split="train")
    with pytest.raises(EvalError):
        export_training([bad], tmp_path / "x")
    good = replace(bad, training_allowed=True)
    assert export_training([good], tmp_path / "x") == 1
    row = json.loads((tmp_path / "x").read_text())
    assert row["target"] is None and "gold" not in row


def test_ledger_incremental_matches_full_and_scope_version():
    ledger = FactLedger()
    for name, value in [
        ("revenue", 1200),
        ("margin", 0.3),
        ("opex", 160),
        ("tax", 0.25),
        ("shares", 100),
    ]:
        ledger.update(name, Fact(value, "test", "2026", "s0", 1))
    ledger.add_derived(
        "profit", ("revenue", "margin", "opex", "tax"), lambda r, m, o, t: (r * m - o) * (1 - t)
    )
    ledger.add_derived("eps", ("profit", "shares"), lambda p, s: p / s)
    assert ledger.update("margin", Fact(0.28, "test", "2026", "s1", 2)) == ["profit", "eps"]
    assert ledger.values["eps"] == pytest.approx(1.32)
    with pytest.raises(ValueError):
        ledger.update("margin", Fact(0.29, "other-unit", "2026", "s2", 3))
    with pytest.raises(ValueError):
        ledger.update("margin", Fact(0.29, "test", "2026", "s2", 1))


def test_paired_case_bootstrap():
    rows = [
        {"case_id": str(c), "mode": m, "numeric_accuracy": 0.3 + (m == "deep") * 0.2}
        for c in range(5)
        for m in ("standard", "deep")
    ]
    result = paired_bootstrap(rows, "standard", "deep")
    assert result["paired_base_cases"] == 5
    assert result["mean_difference"] == pytest.approx(0.2)
    assert paired_bootstrap(rows[:1], "standard", "deep")["status"] == "unavailable"


def test_review_import_does_not_modify_rule_scores(settings, cases, tmp_path):
    directory = coordinator(settings).execute([cases[3]], experiment_id="review")
    target = tmp_path / "review.json"
    assert export_reviews(directory, target) > 0
    payload = json.loads(target.read_text())
    payload["items"][0].update(value=3, rationale="independently checked")
    target.write_text(json.dumps(payload))
    original_review = target.read_text()
    before = Repository(directory).runs()[0]["evaluation"]
    assert import_reviews(directory, target) == 1
    assert target.read_text() == original_review
    assert Repository(directory).runs()[0]["evaluation"] == before


def test_site_portable_sanitized_and_csv_safe(tmp_path):
    rows = [{"run_ref": "x", "case_id": "x", "status": "done", "title": "=BAD()"}]
    build_site(tmp_path, "# Title\n<script>alert(1)</script>", rows, {"trace_source": "fixture"})
    text = (tmp_path / "index.html").read_text()
    assert "<script>alert(1)</script>" not in text
    assert "https://" not in text
    assert (tmp_path / "assets/echarts.min.js").stat().st_size > 100000
    assert "'=BAD()" in csv_text(rows)


def test_cli_shell_defaults_and_failures():
    env = dict(os.environ, QOVEST_PYTHON=sys.executable)
    python = subprocess.run(
        [sys.executable, str(ROOT / "main.py"), "plan"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    shell = subprocess.run(
        ["bash", "scripts/run.sh", "plan"], cwd=ROOT, capture_output=True, text=True, env=env
    )
    assert python.returncode == shell.returncode == 0
    assert json.loads(python.stdout) == json.loads(shell.stdout)
    bad = subprocess.run(
        ["bash", "scripts/run.sh", "plan", "--config", "missing.yaml"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env=env,
    )
    assert bad.returncode != 0
