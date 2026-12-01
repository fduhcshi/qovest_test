from __future__ import annotations

import random
import time
from collections.abc import Callable, Iterator
from urllib.parse import quote, urlparse

import httpx

from ..models import EvalError
from ..security import Redactor
from ..settings import Settings
from .protocol import SSEParser
from .session import CredentialStore


def identifier(value: str) -> str:
    if not value or len(value) > 200 or any(c in value for c in "/\\?\r\n#"):
        raise EvalError("invalid_identifier", "平台返回的标识格式无效")
    return quote(value, safe="")


class QovestClient:
    def __init__(
        self,
        settings: Settings,
        redactor: Redactor,
        *,
        transport=None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        base = settings.secrets.base_url.rstrip("/")
        if not base:
            raise EvalError("missing_configuration", "缺少 API_BASE_URL，请在本地 .env 配置")
        parsed = urlparse(base)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.query
            or parsed.fragment
            or parsed.path not in {"", "/"}
        ):
            raise EvalError("invalid_base_url", "请在本地配置有效的安全主站地址")
        self.config = settings.config
        self.sleep = sleep
        timeout = httpx.Timeout(
            settings.config["http"]["read_idle_timeout_seconds"],
            connect=settings.config["http"]["connect_timeout_seconds"],
        )
        self.http = httpx.Client(
            base_url=base,
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
            headers={"Origin": base, "Referer": base + "/", "x-qovest-tool-result-details": "1"},
        )
        self.credentials = CredentialStore(settings.secrets, redactor)

    def close(self) -> None:
        self.http.close()

    def _status(self, response: httpx.Response) -> None:
        self.credentials.persist_response(
            self.http, response, self.config["session"]["persist_server_cookies"]
        )
        if response.status_code == 401:
            raise EvalError("auth_required", "本地会话已失效，请更新会话文件后恢复", 401)
        if response.status_code == 403:
            raise EvalError("access_denied", "当前功能受访问策略限制", 403)
        if response.status_code == 429:
            raise EvalError("rate_limited", "平台暂时限流", 429)
        if response.status_code >= 400 or response.is_redirect:
            raise EvalError("platform_error", "平台请求未成功", response.status_code)

    def request(self, method: str, path: str, *, body=None, params=None):
        attempts = self.config["http"]["safe_get_max_retries"] if method == "GET" else 1
        for attempt in range(attempts):
            self.credentials.sync(self.http)
            try:
                response = self.http.request(method, path, json=body, params=params)
            except httpx.TransportError:
                if method == "GET" and attempt + 1 < attempts:
                    self.sleep(min(30, 2**attempt + random.random()))
                    continue
                raise EvalError("network_error", "连接中断，写入结果需要核验") from None
            if (
                method == "GET"
                and response.status_code in {429, 500, 502, 503, 504}
                and attempt + 1 < attempts
            ):
                try:
                    wait = min(120, max(0, float(response.headers.get("Retry-After", 2**attempt))))
                except ValueError:
                    wait = min(30, 2**attempt)
                self.sleep(wait)
                continue
            self._status(response)
            if "json" not in response.headers.get("content-type", ""):
                raise EvalError("unsupported_protocol", "平台未返回预期数据结构")
            try:
                envelope = response.json()
            except ValueError:
                raise EvalError("unsupported_protocol", "平台数据无法解析") from None
            if (
                not isinstance(envelope, dict)
                or envelope.get("code") != 0
                or envelope.get("data") is None
            ):
                if isinstance(envelope, dict) and envelope.get("code") == 401:
                    raise EvalError("auth_required", "本地会话需要更新", 401)
                raise EvalError("business_error", "平台业务返回未成功")
            return envelope["data"]
        raise EvalError("network_error", "读取未完成")

    def check_auth(self) -> dict:
        data = self.request("GET", "/api/auth/me")
        if not isinstance(data, dict):
            raise EvalError("unsupported_protocol", "身份检查结构发生变化")
        return {"authenticated": True, "server_updates": self.credentials.server_renewals}

    def list_workspaces(self) -> list[dict]:
        data = self.request("GET", "/api/research/workspaces")
        if not isinstance(data, list):
            raise EvalError("unsupported_protocol", "空间列表结构已变化")
        return data

    def create_conversation(self, workspace_id: str, conversation_id: str | None = None) -> dict:
        body = {"workspaceId": workspace_id}
        if conversation_id:
            identifier(conversation_id)
            body["id"] = conversation_id
        data = self.request("POST", "/api/conversations", body=body)
        if not isinstance(data, dict) or not data.get("id"):
            raise EvalError("unsupported_protocol", "新会话未返回有效标识")
        identifier(data["id"])
        return data

    def get_conversation(self, cid: str) -> dict:
        return self.request("GET", f"/api/conversations/{identifier(cid)}")

    def stop_conversation(self, cid: str) -> dict:
        """Native stop, verified in the authorized cancellation experiment."""
        return self.request("POST", f"/api/conversations/{identifier(cid)}/stop")

    def get_messages(self, cid: str) -> dict:
        data = self.request("GET", f"/api/conversations/{identifier(cid)}/messages")
        if not isinstance(data, dict) or not isinstance(data.get("messages"), list):
            raise EvalError("unsupported_protocol", "消息快照结构已变化")
        return data

    def get_message_detail(self, cid: str, mid: str) -> dict:
        return self.request(
            "GET", f"/api/conversations/{identifier(cid)}/messages/{identifier(mid)}/detail"
        )

    def get_tool_result(self, cid: str, result_id: str) -> dict:
        return self.request(
            "GET",
            f"/api/conversations/{identifier(cid)}/tool-results/detail",
            params={"resultId": result_id},
        )

    def stream(
        self,
        cid: str,
        *,
        message_id: str | None = None,
        prompt: str = "",
        mode: str = "standard",
        workspace_id: str = "",
    ) -> Iterator[dict]:
        if message_id and (
            not 1 <= len(message_id) <= 32 or mode not in {"light", "standard", "deep"}
        ):
            raise EvalError("invalid_message", "消息标识或模式无效")
        path = f"/api/conversations/{identifier(cid)}/" + ("messages" if message_id else "stream")
        method = "POST" if message_id else "GET"
        body = (
            {
                "workspaceId": workspace_id,
                "modeId": mode,
                "messages": [
                    {"id": message_id, "role": "user", "parts": [{"type": "text", "text": prompt}]}
                ],
            }
            if message_id
            else None
        )
        self.credentials.sync(self.http)
        parser = SSEParser()
        started = time.monotonic()
        try:
            with self.http.stream(method, path, json=body) as response:
                self._status(response)
                if response.status_code == 204:
                    return
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    raise EvalError("unsupported_protocol", "未取得预期的执行事件流")
                for chunk in response.iter_bytes():
                    for event in parser.feed(chunk):
                        yield event
                    if (
                        time.monotonic() - started
                        > self.config["http"]["stream_connection_seconds"]
                    ):
                        raise EvalError("stream_reconnect", "连接到达本地续接时间")
                yield from parser.feed(b"", final=True)
        except httpx.TransportError:
            raise EvalError("stream_interrupted", "执行连接中断，需要读取任务快照") from None
