from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

import httpx

from ..models import CaseSpec, EvalError
from ..security import Redactor
from ..settings import Secrets, Settings
from .qovest_client import QovestClient


class FixtureBackend:
    """Deterministic test double. It exercises the same client, parser and collector."""

    def __init__(self, fixture: dict):
        self.fixture = fixture
        self.artifacts = dict(fixture["artifacts"])
        self.conversations: dict[str, list[dict]] = {}
        self.details: dict[tuple[str, str], dict] = {}
        self.business_index = 0
        self.submitted = 0

    @staticmethod
    def envelope(data):
        return httpx.Response(200, json={"code": 0, "data": data})

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/api/auth/me":
            return self.envelope({"authenticated": True})
        if path == "/api/research/workspaces":
            return self.envelope([{"id": "fixture-workspace"}])
        if path == "/api/conversations" and request.method == "POST":
            cid = json.loads(request.content).get("id") or f"fixture-c{len(self.conversations) + 1}"
            self.conversations[cid] = []
            return self.envelope({"id": cid})
        parts = path.split("/")
        cid = parts[3] if len(parts) > 3 else ""
        if len(parts) == 4 and request.method == "GET":
            return (
                self.envelope({"id": cid, "activeRunId": None})
                if cid in self.conversations
                else httpx.Response(404, json={"code": 404, "data": {}})
            )
        if path.endswith("/stop"):
            for message in self.conversations.get(cid, []):
                if message.get("role") == "assistant" and message.get("status") != "completed":
                    message["status"] = "canceled"
            return self.envelope(
                {"cancelRequested": True, "cancelConfirmed": True, "outcome": "stopped"}
            )
        if path.endswith("/messages") and request.method == "POST":
            data = json.loads(request.content)
            user = data["messages"][0]
            prompt = user["parts"][0]["text"]
            collection = "REPORT_BEGIN" in prompt and "逐字读取文件" in prompt
            if collection:
                body = next(
                    (
                        v
                        for k, v in self.artifacts.items()
                        if json.dumps(k, ensure_ascii=False) in prompt
                    ),
                    "",
                )
                text = (
                    "REPORT_BEGIN\n"
                    + body
                    + "REPORT_END\nSOURCE_SHA256: "
                    + hashlib.sha256(body.encode()).hexdigest()
                    + f"\nSOURCE_BYTES: {len(body.encode())}"
                )
            else:
                answers = self.fixture["answers"]
                text = answers[min(self.business_index, len(answers) - 1)]
                self.business_index += 1
                namespace = re.search(r'(?m)^文件输出目录：("[^"\n]+")$', prompt)
                if namespace:
                    prefix = json.loads(namespace.group(1))
                    for name, body in self.fixture["artifacts"].items():
                        text = text.replace('path="' + name + '"', 'path="' + prefix + name + '"')
                        self.artifacts[prefix + name] = body
            self.submitted += 1
            mid = f"fixture-a{self.submitted}"
            tool = {
                "type": "data-tool-presentation",
                "data": {
                    "toolCallId": f"t{self.submitted}",
                    "toolKey": "file_read" if collection else "calculator",
                    "phase": "success",
                    "summary": "合成工具观察",
                    "deferredDetails": {"resultId": f"result-{self.submitted}"},
                    "content": {"kind": "text"},
                },
            }
            all_parts = [{"type": "text", "text": text}, tool]
            if self.fixture.get("subtask") and not collection:
                child = cid + "-child"
                self.conversations[child] = [
                    {
                        "id": "child-a",
                        "role": "assistant",
                        "status": "completed",
                        "parts": [
                            {
                                "type": "data-tool-presentation",
                                "data": {
                                    "toolCallId": "child-t",
                                    "toolKey": "source_check",
                                    "phase": "success",
                                    "summary": "合成资料核对",
                                },
                            }
                        ],
                    }
                ]
                all_parts.append(
                    {
                        "type": "data-tool-presentation",
                        "data": {
                            "toolCallId": "delegate-t",
                            "toolKey": "delegate",
                            "phase": "success",
                            "content": {"kind": "subagent", "reference": {"conversationId": child}},
                        },
                    }
                )
            assistant = {
                "id": mid,
                "role": "assistant",
                "status": "completed",
                "modeId": data["modeId"],
                "metadata": {"hasProcessDetails": True},
                "parts": [{"type": "text", "text": text}],
            }
            self.conversations[cid].extend([user, assistant])
            self.details[(cid, mid)] = {"parts": all_parts}
            events = [
                {"type": "start", "messageId": mid},
                {"type": "reasoning-delta", "delta": "PRIVATE_REASONING_MUST_NOT_PERSIST"},
                {"type": "text-delta", "delta": text},
                tool | {"type": "data-tool-presentation"},
                {
                    "type": "finish",
                    "finishReason": "stop",
                    "messageMetadata": {
                        "modeId": data["modeId"],
                        "totalUsage": {"inputTokens": 100, "outputTokens": 80},
                    },
                },
            ]
            stream = (
                "".join("data: " + json.dumps(e, ensure_ascii=False) + "\n\n" for e in events)
                + "data: [DONE]\n\n"
            )
            return httpx.Response(
                200, headers={"content-type": "text/event-stream"}, content=stream.encode()
            )
        if path.endswith("/messages"):
            return self.envelope({"messages": self.conversations.get(cid, [])})
        if path.endswith("/tool-results/detail"):
            return self.envelope({"summary": "合成工具结果，非真实平台调用"})
        if path.endswith("/detail"):
            return self.envelope(self.details.get((cid, parts[5]), {"parts": []}))
        if path.endswith("/stream"):
            return httpx.Response(204)
        return httpx.Response(404, json={"code": 404, "data": {}})


def fixture_factory(settings: Settings, redactor: Redactor, fixture_path: Path):
    fixtures = json.loads(fixture_path.read_text())
    synthetic = replace(
        settings,
        secrets=Secrets(
            base_url="https://fixture.invalid",
            cookie="fixture_session=synthetic-only",
            cookie_file=None,
            workspace_id="",
        ),
    )

    def factory(case: CaseSpec):
        if not case.fixture or case.fixture not in fixtures:
            raise EvalError("fixture_missing", "该案例没有离线夹具")
        backend = FixtureBackend(fixtures[case.fixture])
        return QovestClient(
            synthetic, redactor, transport=httpx.MockTransport(backend.handle), sleep=lambda _: None
        )

    return factory
