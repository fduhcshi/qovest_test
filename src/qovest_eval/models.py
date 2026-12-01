from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

FAMILIES = {"report", "backtest", "monitor", "futures"}
TERMINAL = {"execution_completed", "execution_failed", "skipped_budget", "invalid_case"}
REMOTE_UNRESOLVED = {
    "submitting",
    "submit_unknown",
    "accepted",
    "running",
    "recovering",
    "connection_lost",
    "client_deadline_reached_remote_unknown",
    "terminal_unknown",
}


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def slug(value: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}", value) or value in {".", ".."}:
        raise ValueError("标识只能包含字母、数字、点、横线及下划线")
    return value


def atomic_write(path: Path, text: str, *, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600 if private else 0o644)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def write_json(path: Path, value: Any, *, private: bool = True) -> None:
    atomic_write(
        path,
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        private=private,
    )


@dataclass
class CaseSpec:
    case_id: str
    family: str
    prompt: str
    title: str = ""
    split: str = "development"
    data_mode: str = "controlled"
    prompt_profile: str = "structured"
    difficulty: str = "medium"
    tags: list[str] = field(default_factory=list)
    as_of: str | None = None
    expected_artifacts: list[str] = field(default_factory=list)
    required_sections: list[str] = field(default_factory=list)
    gold: dict[str, Any] = field(default_factory=dict)
    steps: list[dict[str, Any]] = field(default_factory=list)
    fixture: str | None = None
    training_allowed: bool = False
    mode: str = "auto"
    sources: list[dict[str, Any]] = field(default_factory=list)
    rubric_id: str = "financial_v2"
    cluster_id: str | None = None
    case_version: str = "2.0"
    evaluation_contract: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        slug(self.case_id)
        if self.family not in FAMILIES:
            raise ValueError(f"未知任务族: {self.family}")
        if self.split not in {"train", "development", "heldout"}:
            raise ValueError("未知数据划分")
        if self.mode not in {"auto", "light", "standard", "deep"}:
            raise ValueError("任务模式无效")
        if self.data_mode not in {"controlled", "live"} or not self.prompt:
            raise ValueError("任务数据模式或提示无效")
        if self.as_of:
            dt = datetime.fromisoformat(self.as_of)
            if dt.tzinfo is None:
                raise ValueError("as_of 必须包含时区")
        for step in self.steps:
            if not isinstance(step.get("prompt"), str) or not step["prompt"]:
                raise ValueError("episode 的每一轮必须有 prompt")
            if float(step.get("delay_seconds", 0)) < 0:
                raise ValueError("delay_seconds 不能为负")
            if step.get("as_of") and datetime.fromisoformat(step["as_of"]).tzinfo is None:
                raise ValueError("step.as_of 必须包含时区")

    def turns(self) -> list[dict[str, Any]]:
        return self.steps or [{"prompt": self.prompt, "gold": self.gold, "sources": self.sources}]

    def public(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "family": self.family,
            "title": self.title or self.case_id,
            "split": self.split,
            "data_mode": self.data_mode,
            "difficulty": self.difficulty,
            "steps": len(self.turns()),
            "tags": self.tags,
            "as_of": self.as_of,
        }


def select_mode(case: CaseSpec, override: str = "auto") -> str:
    if override != "auto":
        return override
    if case.mode != "auto":
        return case.mode
    if (
        len(case.turns()) > 1
        or case.difficulty == "hard"
        or {"long_report", "strategy_research", "multi_source"} & set(case.tags)
    ):
        return "deep"
    if case.difficulty == "easy" and len(case.turns()) == 1:
        return "light"
    return "standard"


@dataclass
class Score:
    metric_id: str
    status: str
    value: float | None = None
    n_evaluated: int = 0
    n_expected: int = 0
    n_unknown: int = 0
    method: str = "rule"
    details: list[dict[str, Any]] = field(default_factory=list)


class EvalError(Exception):
    """Safe, user-facing exception: never embed response bodies or secret URLs."""

    def __init__(self, code: str, message: str, status: int | None = None):
        self.code, self.status = code, status
        super().__init__(message)
