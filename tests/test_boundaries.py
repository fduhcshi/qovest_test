import json
from dataclasses import replace

import httpx
import pytest

from qovest_eval.datasets.training import export_training
from qovest_eval.integrations.fixture import FixtureBackend
from qovest_eval.integrations.qovest_client import QovestClient
from qovest_eval.models import EvalError
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.settings import ROOT


def test_training_rejects_future_step_sources(tmp_path, cases):
    c = replace(
        cases[0],
        split="train",
        training_allowed=True,
        sources=[
            {
                "source_id": "F",
                "license": "self_authored",
                "published_at": "2027-01-01T00:00:00+00:00",
            }
        ],
    )
    with pytest.raises(EvalError) as error:
        export_training([c], tmp_path / "tasks.jsonl")
    assert error.value.code == "training_future_evidence"


def test_duplicate_and_cyclic_child_references_bounded(settings, cases):
    f = json.loads((ROOT / "examples/traces/fixtures.json").read_text())[cases[3].fixture]
    backend = FixtureBackend(dict(f, subtask=True))
    child_reads = []

    def handle(request):
        response = backend.handle(request)
        if request.method == "POST" and request.url.path.endswith("/messages"):
            cid = request.url.path.split("/")[3]
            detail = backend.details[(cid, "fixture-a1")]
            delegate = detail["parts"][-1]
            detail["parts"].append(
                {
                    "type": "data-tool-presentation",
                    "data": dict(delegate["data"], toolCallId="duplicate-delegate"),
                }
            )
            child = backend.conversations[cid + "-child"][0]
            child["parts"].append(
                {
                    "type": "data-tool-presentation",
                    "data": {
                        "toolCallId": "cycle",
                        "toolKey": "delegate",
                        "phase": "success",
                        "content": {"kind": "subagent", "reference": {"conversationId": cid}},
                    },
                }
            )
        if request.method == "GET" and "-child/messages" in request.url.path:
            child_reads.append(request)
        return response

    c = RunCoordinator(settings, None, fixture=True)
    c.factory = lambda case: QovestClient(
        settings, c.redactor, transport=httpx.MockTransport(handle)
    )
    directory = c.execute([cases[3]], experiment_id="cyclic-child")
    assert Repository(directory).runs()[0]["status"] == "execution_completed"
    assert len(child_reads) == 1
