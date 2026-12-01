from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Callable

from ..models import EvalError, atomic_write, write_json
from ..security import safe_artifact_name


def parse_readback(text: str) -> tuple[str, bool, str | None]:
    start = re.search(r"(?m)^REPORT_(?:BEGIN|CONTINUE_BEGIN|FINAL_BEGIN)\r?$", text)
    if not start:
        raise EvalError("readback_format", "原文取回未提供有效边界")
    body = text[start.end() :]
    if body.startswith("\r\n"):
        body = body[2:]
    elif body.startswith("\n"):
        body = body[1:]
    end = re.search(r"(?m)^REPORT_END\r?$", body)
    continuation = re.search(r"(?m)^CONTINUE_FROM:\s*(.+)$", body)
    cut = end.start() if end else continuation.start() if continuation else len(body)
    payload = body[:cut]
    if payload.endswith("\n"):
        payload = payload[:-1]
    return payload, bool(end), continuation.group(1).strip() if continuation else None


class ArtifactCollector:
    def collect(
        self,
        text: str,
        directory: Path,
        submit: Callable[[str, int], str] | None,
        limit: int,
        *,
        expected_namespace: str | None = None,
    ) -> dict:
        references = re.findall(r'<workspace-file\s+path=["\']([^"\']+)["\'][^>]*>', text)
        records = []
        used = 0
        for path in dict.fromkeys(references):
            if expected_namespace and not path.startswith(expected_namespace):
                records.append({"path": path, "status": "blocked", "reason": "namespace_mismatch"})
                continue
            try:
                name = safe_artifact_name(path)
            except ValueError:
                records.append({"path": "[invalid]", "status": "blocked", "reason": "unsafe_path"})
                continue
            record = {
                "path": path,
                "name": name,
                "status": "claimed_only",
                "source": "platform_reference",
            }
            if (
                Path(name).suffix.lower() in {".md", ".txt", ".csv", ".json", ".py"}
                and submit
                and used < limit
            ):
                parts, full, marker = [], False, None
                sha = None
                while used < limit and not full:
                    prompt = (
                        "本轮仅取回已存在文件，不重新研究、不修改文件。请逐字读取文件 "
                        + json.dumps(path, ensure_ascii=False)
                        + (f"，从章节 {marker} 继续" if marker else "，从文件第一行开始")
                        + "。首行 REPORT_BEGIN，之后原文，不要外套代码围栏。文件末尾独立一行 REPORT_END，"
                        "其后使用工具实际计算并给出 SOURCE_SHA256 和 SOURCE_BYTES。若长度受限，在完整章节边界写 CONTINUE_FROM: 下一章节标题；不要改写或压缩。"
                    )
                    try:
                        index = used
                        used += 1
                        response = submit(prompt, index)
                        part, full, marker = parse_readback(response)
                    except EvalError as error:
                        record["reason"] = error.code
                        break
                    parts.append(part)
                    found = re.search(r"SOURCE_SHA256:\s*([a-fA-F0-9]{64})\b", response)
                    if found:
                        sha = found.group(1).lower()
                    if not full and not marker:
                        break
                if parts:
                    # Only separator/newline candidates change; never rewrite internal text or numbers.
                    candidates = [
                        sep.join(parts) + trailing
                        for sep in ("\n\n", "\n", "")
                        for trailing in ("\n", "")
                    ]
                    candidate = candidates[0]
                    match = next(
                        (
                            s
                            for s in candidates
                            if sha and hashlib.sha256(s.encode()).hexdigest() == sha
                        ),
                        None,
                    )
                    if match is not None:
                        candidate = match
                    file_path = (
                        directory
                        / "files"
                        / (hashlib.sha256(path.encode()).hexdigest()[:8] + "-" + name)
                    )
                    atomic_write(file_path, candidate, private=True)
                    record.update(
                        status="retrieved" if full else "partial",
                        local_file=str(file_path.relative_to(directory)),
                        bytes=len(candidate.encode()),
                        sha256=hashlib.sha256(candidate.encode()).hexdigest(),
                        integrity="provider_hash_matched"
                        if match is not None
                        else "hash_mismatch"
                        if sha
                        else "source_hash_unavailable",
                    )
            records.append(record)
        # Inline code is captured as evidence, never automatically executed.
        for i, code in enumerate(re.findall(r"```python\s*\n(.*?)\n```", text, re.S)):
            path = directory / "files" / f"inline-{i + 1}.py"
            atomic_write(path, code + "\n", private=True)
            records.append(
                {
                    "name": path.name,
                    "status": "retrieved",
                    "source": "inline_response",
                    "local_file": str(path.relative_to(directory)),
                    "integrity": "inline_only",
                }
            )
        result = {
            "artifacts": records,
            "readback_messages": used,
            "status": "not_required"
            if not records
            else "retrieved"
            if all(r["status"] == "retrieved" for r in records)
            else "partial"
            if any(r["status"] == "retrieved" for r in records)
            else "claimed_only",
        }
        write_json(directory / "manifest.json", result)
        return result
