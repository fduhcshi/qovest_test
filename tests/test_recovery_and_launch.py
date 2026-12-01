import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx
import pytest

from qovest_eval.collection.artifacts import ArtifactCollector
from qovest_eval.integrations.fixture import FixtureBackend
from qovest_eval.integrations.qovest_client import QovestClient
from qovest_eval.launcher import inspect_job, job_path, stop_job
from qovest_eval.models import write_json
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.settings import ROOT


def test_resume_unknown_finds_original_user_without_resubmitting(settings, cases):
    fixture = json.loads((ROOT / "examples/traces/fixtures.json").read_text())[cases[3].fixture]
    backend = FixtureBackend(fixture)
    pending = []

    def handle(request):
        if request.method == "POST" and request.url.path.endswith("/messages"):
            pending.append(request)
            raise httpx.ReadTimeout("lost", request=request)
        return backend.handle(request)

    def make():
        c = RunCoordinator(settings, None, fixture=True)
        c.factory = lambda case: QovestClient(
            settings, c.redactor, transport=httpx.MockTransport(handle)
        )
        return c

    directory = make().execute([cases[3]], experiment_id="resume-original")
    assert Repository(directory).runs()[0]["status"] == "submit_unknown"
    backend.handle(pending[0])  # The remote snapshot becomes visible later.
    make().execute([cases[3]], experiment_id="resume-original", resume=True)
    assert Repository(directory).runs()[0]["status"] == "execution_completed"
    assert len(pending) == 1 and Repository(directory).message_count() == 1


def test_budget_and_live_monitor_limits_are_visible(settings, cases):
    settings.config["run"]["max_user_messages"] = 1
    backend = FixtureBackend(
        json.loads((ROOT / "examples/traces/fixtures.json").read_text())[cases[-1].fixture]
    )
    c = RunCoordinator(settings, None, fixture=True)
    c.factory = lambda case: QovestClient(
        settings, c.redactor, transport=httpx.MockTransport(backend.handle)
    )
    directory = c.execute([cases[-1]], experiment_id="limited")
    r = Repository(directory).runs()[0]
    assert r["status"] == "skipped_budget" and len(r["business_turns"]) == 1
    assert backend.submitted == 1


def test_segmented_readback_preserves_internal_characters(tmp_path):
    import hashlib

    body = "# A\nfirst\n\n# B\nsecond\n"
    replies = [
        "REPORT_BEGIN\n# A\nfirst\nCONTINUE_FROM: # B",
        "REPORT_BEGIN\n# B\nsecond\nREPORT_END\nSOURCE_SHA256: "
        + hashlib.sha256(body.encode()).hexdigest(),
    ]
    result = ArtifactCollector().collect(
        '<workspace-file path="report.md"/>', tmp_path, lambda p, i: replies[i], 2
    )
    artifact = result["artifacts"][0]
    assert artifact["integrity"] == "provider_hash_matched"
    assert (tmp_path / artifact["local_file"]).read_text() == body


@pytest.mark.parametrize("success", [True, False])
def test_background_actual_exit_status(success):
    experiment = "test-background-" + uuid.uuid4().hex[:8]
    args = (
        ["replay", "--max-cases", "1", "--repetitions", "1", "--experiment-id", experiment]
        if success
        else ["plan", "--config", "missing-test.yaml"]
    )
    env = dict(os.environ, QOVEST_PYTHON=sys.executable)
    proc = subprocess.run(
        ["bash", "scripts/run.sh", "--background", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0
    initial, _ = json.JSONDecoder().raw_decode(proc.stdout)
    job = initial["job_id"]
    for _ in range(100):
        result = inspect_job(job)
        if result["status"] in {"completed", "failed_or_paused"}:
            break
        time.sleep(0.1)
    assert result["status"] == ("completed" if success else "failed_or_paused")
    assert result["exit_code"] == (0 if success else 2)
    assert Path(result["log"]).exists()
    assert result.get("pid")
    with pytest.raises(ValueError):
        stop_job(job)


def test_stop_refuses_unverified_pid():
    job = "test-stop-" + uuid.uuid4().hex[:8]
    write_json(
        job_path(job),
        {
            "job_id": job,
            "pid": os.getpid(),
            "status": "running",
            "process_identity": "different-process",
        },
    )
    with pytest.raises(ValueError):
        stop_job(job)


def test_fresh_conversation_memory_conditions(settings, cases):
    settings.config["run"]["condition"] = "fresh_full_history"
    fixture = json.loads((ROOT / "examples/traces/fixtures.json").read_text())[cases[-1].fixture]
    backend = FixtureBackend(fixture)
    prompts = []

    def handle(request):
        if request.method == "POST" and request.url.path.endswith("/messages"):
            prompts.append(json.loads(request.content)["messages"][0]["parts"][0]["text"])
        return backend.handle(request)

    c = RunCoordinator(settings, None, fixture=True)
    c.factory = lambda case: QovestClient(
        settings, c.redactor, transport=httpx.MockTransport(handle)
    )
    directory = c.execute([cases[-1]], experiment_id="memory-condition")
    assert len(backend.conversations) == 6
    assert "此前逐轮公开输入与回答" in prompts[-1]
    assert "gold" not in prompts[-1]
    assert len(Repository(directory).runs()[0]["business_turns"]) == 6
