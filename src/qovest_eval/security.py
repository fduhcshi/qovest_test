from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path
from typing import Any


class Redactor:
    def __init__(self, secrets: list[str] | None = None):
        self.values: set[str] = set()
        for value in secrets or []:
            self.add(value)

    def add(self, value: str) -> None:
        if not value:
            return
        self.values.add(value)
        for part in value.split(";"):
            if "=" in part:
                v = part.split("=", 1)[1].strip()
                if len(v) > 6:
                    self.values.add(v)

    def text(self, value: str) -> str:
        for secret in sorted(self.values, key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        value = re.sub(r"eyJ[A-Za-z0-9_-]{12,}(?:\.[A-Za-z0-9_-]+){1,2}", "[TOKEN]", value)
        value = re.sub(
            r"(?i)(cookie|authorization|accesskeysecret|securitytoken)\s*[:=]\s*[^\r\n]+",
            r"\1: [REDACTED]",
            value,
        )
        value = re.sub(r"(?i)((?:phone|mobile|手机号)\s*[:=：]\s*)1[3-9]\d{9}", r"\1[PHONE]", value)
        value = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[EMAIL]", value)
        return value

    def clean(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            return [self.clean(x) for x in value]
        if isinstance(value, dict):
            return {
                k: (
                    "[NOT_RETAINED]"
                    if re.search(r"(?i)reasoning|chain.?of.?thought|private.?thought", k)
                    else "[REDACTED]"
                    if re.search(
                        r"(?i)cookie|authorization|password|secret|token$|^phone$|^mobile$", k
                    )
                    and k not in {"inputTokens", "outputTokens", "totalTokens"}
                    else self.clean(v)
                )
                for k, v in value.items()
            }
        return value


class SafeFilter(logging.Filter):
    def __init__(self, redactor: Redactor):
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = self.redactor.text(record.getMessage())
        record.args = ()
        if record.exc_info:
            record.exc_info = None
        return True


def configure_logger(path: Path, redactor: Redactor) -> logging.Logger:
    logger = logging.getLogger(f"qovest_eval.{hashlib.sha256(str(path).encode()).hexdigest()[:10]}")
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        path.parent.mkdir(parents=True, exist_ok=True)
        for handler in [logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler()]:
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            handler.addFilter(SafeFilter(redactor))
            logger.addHandler(handler)
    return logger


def safe_artifact_name(value: str) -> str:
    normalized = value.replace("\\", "/")
    if normalized.startswith("/") or ".." in normalized.split("/") or "\x00" in value:
        raise ValueError("产物路径无效")
    name = Path(normalized).name
    if not name or len(name.encode()) > 220:
        name = hashlib.sha256(value.encode()).hexdigest()[:24] + ".txt"
    return name
