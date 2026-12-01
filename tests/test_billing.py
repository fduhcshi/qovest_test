import json

import httpx
import pytest

from qovest_eval.integrations.billing import check_research_access, message_billing_error
from qovest_eval.integrations.fixture import FixtureBackend
from qovest_eval.integrations.qovest_client import QovestClient
from qovest_eval.models import EvalError
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.settings import ROOT


@pytest.mark.parametrize(
    "metadata, expected",
    [
        ({"errorCode": "billing_insufficient_credits"}, "credits_exhausted"),
        ({"errorCode": "billing_account_quota_negative"}, "credits_exhausted"),
        (
            {"originFailure": {"code": "billing_service_stopped", "reason": "credits_exhausted"}},
            "credits_exhausted",
        ),
        (
            {"originFailure": {"code": "billing_service_stopped", "reason": "account_abnormal"}},
            "billing_blocked",
        ),
        ({"errorCode": "MODEL_GENERATION_FAILED"}, None),
    ],
)
def test_native_billing_failure_codes(metadata, expected):
    assert message_billing_error({"status": "failed", "metadata": metadata}) == expected
    assert message_billing_error({"status": "completed", "metadata": metadata}) is None


def test_empty_balance_preflight_never_submits():
    class Client:
        def request(self, method, path):
            assert method == "GET"
            return (
                {"serviceState": "open", "reason": None}
                if path.endswith("access-state")
                else {"surplusIsZero": True}
            )

    with pytest.raises(EvalError) as e:
        check_research_access(Client())
    assert e.value.code == "credits_exhausted"


def test_failed_credit_message_pauses_batch_without_business_retries(settings, cases):
    settings.config["run"].update(max_attempts=3, max_active_jobs=1, batch_size=1)
    fixture = json.loads((ROOT / "examples/traces/fixtures.json").read_text())[cases[3].fixture]
    backend = FixtureBackend(fixture)

    def handle(request):
        response = backend.handle(request)
        if request.method == "POST" and request.url.path.endswith("/messages"):
            cid = request.url.path.split("/")[3]
            message = backend.conversations[cid][-1]
            message.update(
                status="failed",
                metadata={
                    "originFailure": {
                        "code": "billing_service_stopped",
                        "reason": "credits_exhausted",
                    }
                },
                parts=[],
            )
        return response

    c = RunCoordinator(settings, None, fixture=True)
    c.factory = lambda case: QovestClient(
        settings, c.redactor, transport=httpx.MockTransport(handle)
    )
    directory = c.execute(cases[3:5], experiment_id="quota-pauses")
    rows = Repository(directory).runs()
    assert backend.submitted == 1
    assert len(rows) == 2
    assert sorted(r["status"] for r in rows) == ["blocked_credits", "planned"]
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["status"] == "paused" and manifest["resource_block"] == "credits_exhausted"
