from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from http.cookies import SimpleCookie

import httpx

from ..models import EvalError, atomic_write
from ..security import Redactor
from ..settings import Secrets


class CredentialStore:
    """Reload a local session file and persist only server-issued session changes."""

    def __init__(self, secrets: Secrets, redactor: Redactor):
        self.secrets, self.redactor = secrets, redactor
        self.lock = threading.RLock()
        self.loaded_hash: str | None = None
        self.last_blob = ""
        self.server_renewals = 0

    def read(self) -> str:
        if self.secrets.cookie_file:
            try:
                blob = self.secrets.cookie_file.read_text(encoding="utf-8").strip()
            except OSError:
                raise EvalError(
                    "missing_credentials", "无法读取本地会话文件，请使用 auth import"
                ) from None
        else:
            blob = self.secrets.cookie.strip()
        if blob.lower().startswith("cookie:"):
            blob = blob.split(":", 1)[1].strip()
        if not blob or "\n" in blob or "\r" in blob:
            raise EvalError("missing_credentials", "请配置有效的本地会话凭证")
        self.redactor.add(blob)
        return blob

    def sync(self, client: httpx.Client) -> None:
        with self.lock:
            blob = self.read()
            digest = hashlib.sha256(blob.encode()).hexdigest()
            if digest == self.loaded_hash:
                return
            parsed = SimpleCookie()
            try:
                parsed.load(blob)
            except Exception:
                raise EvalError("invalid_credentials", "会话文件格式无效") from None
            if not parsed:
                raise EvalError("invalid_credentials", "会话文件格式无效")
            client.cookies.clear()
            for key, morsel in parsed.items():
                client.cookies.set(key, morsel.value, domain=client.base_url.host, path="/")
            self.loaded_hash, self.last_blob = digest, blob

    def persist_response(
        self, client: httpx.Client, response: httpx.Response, enabled: bool
    ) -> None:
        if not response.headers.get_list("set-cookie"):
            return
        with self.lock:
            if response.url.host != client.base_url.host:
                return
            self.server_renewals += 1
            for c in client.cookies.jar:
                self.redactor.add(c.value)
            if not enabled or not self.secrets.cookie_file:
                return
            # Never overwrite a session that the user replaced while a request was in flight.
            try:
                if hashlib.sha256(self.read().encode()).hexdigest() != self.loaded_hash:
                    return
            except EvalError:
                return
            host = client.base_url.host
            now = time.time()
            blob = "; ".join(
                f"{c.name}={c.value}"
                for c in client.cookies.jar
                if c.domain.lstrip(".") == host or host.endswith("." + c.domain.lstrip("."))
                if c.expires is None or c.expires > now
            )
            if not blob:
                return
            atomic_write(self.secrets.cookie_file, blob + "\n", private=True)
            self.last_blob = blob
            self.loaded_hash = hashlib.sha256(blob.encode()).hexdigest()
            self.redactor.add(blob)

    def expiry_hint(self) -> float | None:
        """Unverified token metadata is a warning hint, never an authentication decision."""
        expiries = []
        for part in self.last_blob.split(";"):
            if "=" not in part:
                continue
            token = part.split("=", 1)[1].strip().split(".")[0]
            try:
                payload = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
                if isinstance(payload, dict) and type(payload.get("exp")) in {int, float}:
                    expiries.append(float(payload["exp"]))
            except Exception:
                pass
        return min(expiries) if expiries else None


class SessionKeeper:
    def __init__(self, client, config: dict, logger):
        self.client, self.config, self.logger = client, config, logger
        self.stop_event = threading.Event()
        self.invalid = threading.Event()
        self.thread: threading.Thread | None = None

    def _loop(self) -> None:
        while not self.stop_event.wait(self.config["keepalive_interval_seconds"]):
            try:
                self.client.check_auth()
                self.invalid.clear()
                hint = self.client.credentials.expiry_hint()
                if hint is not None and hint - time.time() < self.config["expiry_warning_seconds"]:
                    self.logger.warning("会话可能接近固定到期时间；正常访问不保证延长有效期")
                self.logger.info(
                    "会话检查正常；服务端下发更新次数=%s", self.client.credentials.server_renewals
                )
            except EvalError as error:
                if error.code in {"auth_required", "missing_credentials", "invalid_credentials"}:
                    self.invalid.set()
                    self.logger.warning("需要更新本地会话文件；已停止新的任务提交")
                else:
                    self.logger.warning("会话检查暂未成功: %s", error.code)

    def start(self) -> None:
        if self.config["keepalive_enabled"]:
            self.thread = threading.Thread(target=self._loop, name="session-check", daemon=True)
            self.thread.start()

    def close(self) -> None:
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=5)
