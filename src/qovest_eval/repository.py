from __future__ import annotations

import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

from .models import EvalError, utcnow, write_json


class Repository:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(directory, 0o700)
        self.db_path = directory / "experiment.sqlite"
        self.lock = threading.RLock()
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS intents (
                  id TEXT PRIMARY KEY, run_id TEXT NOT NULL, phase TEXT NOT NULL,
                  message_id TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            """)

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        db.execute("PRAGMA journal_mode=WAL")
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        finally:
            db.close()

    @contextmanager
    def worker_lock(self):
        import fcntl

        with (self.directory / ".worker.lock").open("a+") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise EvalError("worker_active", "同一个实验已有后台进程，请勿重复启动") from None
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def put(self, record: dict) -> None:
        record = dict(record, updated_at=utcnow())
        with self.lock, self.connection() as db:
            db.execute(
                "INSERT OR REPLACE INTO runs VALUES (?,?)",
                (record["run_ref"], json.dumps(record, ensure_ascii=False)),
            )
        write_json(self.directory / "cases" / record["run_ref"] / "lifecycle.json", record)

    def runs(self) -> list[dict]:
        with self.connection() as db:
            return [
                json.loads(r["payload"]) for r in db.execute("SELECT payload FROM runs ORDER BY id")
            ]

    def get(self, run_ref: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_ref,)).fetchone()
        if not row:
            raise ValueError("运行记录不存在")
        return json.loads(row["payload"])

    def reserve(self, intent: dict, max_messages: int) -> dict:
        with self.lock, self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM intents WHERE id=?", (intent["id"],)).fetchone()
            if row:
                return json.loads(row["payload"])
            if db.execute("SELECT COUNT(*) FROM intents").fetchone()[0] >= max_messages:
                raise EvalError("message_budget", "已达到本次消息预算")
            db.execute(
                "INSERT INTO intents VALUES (?,?,?,?,?)",
                (
                    intent["id"],
                    intent["run_ref"],
                    intent["phase"],
                    intent["message_id"],
                    json.dumps(intent),
                ),
            )
        return intent

    def intent(self, intent_id: str) -> dict | None:
        with self.connection() as db:
            row = db.execute("SELECT payload FROM intents WHERE id=?", (intent_id,)).fetchone()
            return json.loads(row["payload"]) if row else None

    def update_intent(self, intent: dict) -> None:
        with self.lock, self.connection() as db:
            db.execute(
                "UPDATE intents SET payload=? WHERE id=?", (json.dumps(intent), intent["id"])
            )

    def message_count(self) -> int:
        with self.connection() as db:
            return db.execute("SELECT COUNT(*) FROM intents").fetchone()[0]
