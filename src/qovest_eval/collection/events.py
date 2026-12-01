from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

from ..models import utcnow, write_json
from ..security import Redactor


def assistant_after(snapshot: dict, user_message_id: str) -> dict | None:
    found = False
    for message in snapshot.get("messages", []):
        if message.get("id") == user_message_id:
            found = True
        elif found and message.get("role") == "assistant":
            return message
        elif found and message.get("role") == "user":
            break
    return None


def visible_text(message: dict) -> str:
    return "\n".join(p.get("text", "") for p in message.get("parts", []) if p.get("type") == "text")


class EventCollector:
    def __init__(self, directory: Path, redactor: Redactor):
        self.directory, self.redactor = directory, redactor
        self.directory.mkdir(parents=True, exist_ok=True)
        self.calls: dict[str, dict] = {}
        self.message_id: str | None = None
        self.confirmed_mode: str | None = None
        self.provider_run_id: str | None = None
        self.usage: dict = {}
        self.counts: Counter = Counter()
        self.text = ""
        self.connection = 0
        self.finished = False
        self.finish_reason = None
        self.first_visible_at = None
        self.first_event_at = None

    def begin_connection(self) -> None:
        self.connection += 1
        self.text = ""
        self.finished = False

    def _presentation(self, data: dict, cid: str, mid: str) -> None:
        call_id = data.get("toolCallId")
        if not call_id:
            return
        key = f"{cid}:{mid}:{call_id}"
        previous = self.calls.get(key, {})
        safe = {
            k: data[k]
            for k in (
                "toolCallId",
                "toolKey",
                "phase",
                "summary",
                "executionKind",
                "deferredDetails",
                "detailsKind",
                "detailTables",
                "content",
                "config",
            )
            if k in data
        }
        self.calls[key] = dict(
            previous, **self.redactor.clean(safe), conversation_id=cid, message_id=mid
        )

    def consume(self, event: dict, cid: str) -> None:
        kind = event.get("type", "unknown")
        self.counts[kind] += 1
        now = utcnow()
        self.first_event_at = self.first_event_at or now
        if "reasoning" in kind or kind in {"analysis", "analysis-delta"}:
            return
        if kind == "start":
            self.message_id = event.get("messageId") or self.message_id
        elif kind == "text-delta":
            self.first_visible_at = self.first_visible_at or now
            self.text += event.get("delta", "")
        elif kind == "data-tool-presentation":
            self._presentation(event.get("data", {}), cid, self.message_id or "pending")
        elif kind == "finish":
            self.finished = True
            self.finish_reason = event.get("finishReason")
            meta = event.get("messageMetadata", {})
            self.confirmed_mode = meta.get("modeId")
            self.provider_run_id = meta.get("runId")
            self.usage = meta.get("totalUsage", {})
        # Do not retain arbitrary raw input, tool command strings, or unknown payloads.
        safe = {"type": kind, "connection": self.connection, "observed_at": now}
        for field in (
            "messageId",
            "toolCallId",
            "toolName",
            "preliminary",
            "finishReason",
            "delta",
        ):
            if field in event:
                safe[field] = event[field]
        if kind == "data-tool-presentation":
            data = event.get("data", {})
            safe["presentation"] = {
                k: data[k] for k in ("toolCallId", "toolKey", "phase", "summary") if k in data
            }
        with (self.directory / "events.sanitized.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(self.redactor.clean(safe), ensure_ascii=False) + "\n")

    def apply_message(self, message: dict, cid: str, *, root: bool = True) -> None:
        mid = message.get("id", "unknown")
        if root:
            self.message_id = mid
            self.text = visible_text(message)
            self.confirmed_mode = (
                message.get("modeId")
                or message.get("metadata", {}).get("modeId")
                or self.confirmed_mode
            )
        for part in message.get("parts", []):
            if part.get("type") == "data-tool-presentation":
                self._presentation(part.get("data", {}), cid, mid)

    def save(self) -> dict:
        # Re-key provisional rows once the canonical assistant identifier is available.
        canonical = {}
        for key, call in self.calls.items():
            if call["message_id"] == "pending" and self.message_id:
                call = dict(call, message_id=self.message_id)
            canonical[f"{call['conversation_id']}:{call['message_id']}:{call['toolCallId']}"] = call
        self.calls = canonical
        write_json(self.directory / "tool_calls.json", list(self.calls.values()))
        summary = {
            "calls": len(self.calls),
            "by_tool": dict(Counter(c.get("toolKey", "unknown") for c in self.calls.values())),
            "by_phase": dict(Counter(c.get("phase", "unknown") for c in self.calls.values())),
            "reasoning_events_discarded": sum(
                n for k, n in self.counts.items() if k.startswith("reasoning")
            ),
            "confirmed_mode": self.confirmed_mode,
            "provider_usage": self.usage,
            "usage_scope": "provider_root_turn_reported_not_independently_audited",
            "first_event_at": self.first_event_at,
            "first_visible_at": self.first_visible_at,
        }
        write_json(self.directory / "trace_summary.json", summary)
        return summary
