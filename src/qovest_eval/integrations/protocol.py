from __future__ import annotations

import codecs
import json

from ..models import EvalError


class SSEParser:
    """Incremental UTF-8/SSE parser, including CRLF split across packets."""

    def __init__(self, max_frame_chars: int = 4_000_000):
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.buffer = ""
        self.data: list[str] = []
        self.max_frame_chars = max_frame_chars

    def _line(self, line: str) -> list[dict]:
        if not line:
            if not self.data:
                return []
            payload = "\n".join(self.data)
            self.data.clear()
            if payload == "[DONE]":
                return [{"type": "stream-done"}]
            try:
                event = json.loads(payload)
            except ValueError:
                raise EvalError("invalid_sse", "事件数据格式无效") from None
            if not isinstance(event, dict):
                raise EvalError("invalid_sse", "事件结构无效")
            return [event]
        if line.startswith(":"):
            return []
        field, sep, value = line.partition(":")
        if field == "data":
            self.data.append(value[1:] if value.startswith(" ") else value)
        return []

    def feed(self, chunk: bytes, *, final: bool = False) -> list[dict]:
        try:
            self.buffer += self.decoder.decode(chunk, final=final)
        except UnicodeDecodeError:
            raise EvalError("invalid_sse", "事件字符编码无效") from None
        if len(self.buffer) + sum(map(len, self.data)) > self.max_frame_chars:
            raise EvalError("oversized_sse", "单个事件超出允许大小")
        out: list[dict] = []
        while True:
            indexes = [i for c in ("\r", "\n") if (i := self.buffer.find(c)) >= 0]
            if not indexes:
                break
            idx = min(indexes)
            if self.buffer[idx:] == "\r" and not final:
                break
            width = 2 if self.buffer[idx : idx + 2] == "\r\n" else 1
            line, self.buffer = self.buffer[:idx], self.buffer[idx + width :]
            out.extend(self._line(line))
        if final:
            if self.buffer:
                out.extend(self._line(self.buffer))
                self.buffer = ""
            out.extend(self._line(""))
        return out
