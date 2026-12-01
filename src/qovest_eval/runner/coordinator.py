from __future__ import annotations

import hashlib
import json
import random
import signal
import threading
import time
import uuid
from collections import deque
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, replace
from pathlib import Path

from ..collection.artifacts import ArtifactCollector
from ..collection.events import EventCollector, assistant_after
from ..evaluation.rules import RuleEvaluator
from ..integrations.billing import check_research_access, message_billing_error
from ..integrations.session import SessionKeeper
from ..models import (
    REMOTE_UNRESOLVED,
    TERMINAL,
    CaseSpec,
    EvalError,
    atomic_write,
    select_mode,
    slug,
    utcnow,
    write_json,
)
from ..provenance import environment_record
from ..repository import Repository
from ..security import Redactor, configure_logger
from ..settings import Settings


class RunCoordinator:
    def __init__(self, settings: Settings, client_factory, *, fixture: bool = False):
        self.settings, self.factory, self.fixture = settings, client_factory, fixture
        self.config = settings.config
        self.stop = threading.Event()
        self.redactor = Redactor([settings.secrets.cookie])
        self.repo: Repository | None = None
        self.logger = None
        self.started = 0.0
        self._workspace_lock = threading.RLock()
        self._workspace_cache: str | None = None
        self._batch_keeper: SessionKeeper | None = None
        self._last_health = 0.0
        self._progress_lock = threading.Lock()

    def _stopping(self):
        if self.repo and (self.repo.directory / "STOP").exists():
            self.stop.set()
        return self.stop.is_set()

    def worker_count(self, count: int) -> int:
        configured = self.config["run"]["max_active_jobs"]
        return min(
            count,
            10,
            self.config["run"]["batch_size"],
            count if configured == "all" else configured,
        )

    def plan(self, cases: list[CaseSpec], modes: list[str] | None = None) -> dict:
        selected = cases[: self.config["run"]["max_cases"]]
        conditions = modes or [self.config["run"]["selected_mode"]]
        work = [
            {**c.public(), "requested_mode": select_mode(c, m), "repeat": r + 1}
            for c in selected
            for m in conditions
            for r in range(self.config["run"]["repetitions"])
        ]
        return {
            "base_cases": len(selected),
            "runs": len(work),
            "business_messages": sum(c["steps"] for c in work),
            "message_budget": self.config["run"]["max_user_messages"],
            "max_active_jobs": self.config["run"]["max_active_jobs"],
            "effective_workers": self.worker_count(len(work)),
            "repetitions": self.config["run"]["repetitions"],
            "max_attempts": self.config["run"]["max_attempts"],
            "max_business_messages_with_retries": sum(c["steps"] for c in work)
            * self.config["run"]["max_attempts"],
            "launch_strategy": "bounded_batches_retry_execution_failures_only",
            "business_budget_sufficient": self.config["run"]["max_user_messages"]
            >= sum(c["steps"] for c in work),
            "tasks": work,
            "trace_source": "fixture" if self.fixture else "platform",
            "online": not self.fixture and self.config["run"]["online"],
        }

    def execute(
        self,
        cases: list[CaseSpec],
        *,
        experiment_id: str | None = None,
        modes: list[str] | None = None,
        resume: bool = False,
    ) -> Path:
        experiment_id = slug(
            experiment_id
            or ("experiment-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6])
        )
        directory = self.settings.path(self.config["run"]["output_dir"]) / experiment_id
        existing = (directory / "manifest.json").exists()
        if existing and not resume:
            raise EvalError("experiment_exists", "实验已存在，请使用 resume")
        if resume and not existing:
            raise EvalError("missing_experiment", "未找到实验")
        self.repo = Repository(directory)
        self.logger = configure_logger(directory / "run.log", self.redactor)
        self.started = time.monotonic()
        with self.repo.worker_lock():
            if not existing:
                write_json(
                    directory / "manifest.json",
                    {
                        "experiment_id": experiment_id,
                        "created_at": utcnow(),
                        "trace_source": "fixture" if self.fixture else "platform",
                        "config": self.config,
                        "status": "running",
                        "schema_version": "1.0",
                    },
                )
                atomic_write(
                    directory / "config.public.yaml",
                    __import__("yaml").safe_dump(self.config, allow_unicode=True),
                    private=True,
                )
                write_json(
                    directory / "environment.json",
                    environment_record(self.settings.root, [asdict(c) for c in cases]),
                )
                index = 0
                for case in cases[: self.config["run"]["max_cases"]]:
                    for mode in modes or [self.config["run"]["selected_mode"]]:
                        for repeat in range(self.config["run"]["repetitions"]):
                            index += 1
                            self.repo.put(
                                {
                                    "run_ref": f"run-{index:05}",
                                    "case": asdict(case),
                                    "case_id": case.case_id,
                                    "family": case.family,
                                    "title": case.title or case.case_id,
                                    "request_mode": select_mode(case, mode),
                                    "confirmed_mode": None,
                                    "repeat": repeat + 1,
                                    "attempt": 1,
                                    "base_run_ref": f"run-{index:05}",
                                    "status": "planned",
                                    "artifact_status": "pending",
                                    "evaluation_status": "pending",
                                    "trace_source": "fixture" if self.fixture else "platform",
                                    "step_index": 0,
                                    "business_turns": [],
                                    "collection_turns": [],
                                    "created_at": utcnow(),
                                    "workspace_isolation": "shared_workspace_fresh_conversation",
                                    "artifact_namespace": f"eval-runs/{experiment_id}/run-{index:05}/",
                                }
                            )
            else:
                manifest = json.loads((directory / "manifest.json").read_text())
                if (manifest["trace_source"] == "fixture") != self.fixture:
                    raise EvalError("trace_source_mismatch", "不能混合离线夹具与平台实验")
                manifest.setdefault("initial_config", manifest["config"])
                manifest["config"] = self.config
                manifest.setdefault("resume_history", []).append(
                    {
                        "at": utcnow(),
                        "max_active_jobs": self.config["run"]["max_active_jobs"],
                        "max_user_messages": self.config["run"]["max_user_messages"],
                    }
                )
                write_json(directory / "manifest.json", manifest)
                atomic_write(
                    directory / "config.public.yaml",
                    __import__("yaml").safe_dump(self.config, allow_unicode=True),
                    private=True,
                )
            self._progress()
            ticker = threading.Thread(target=self._progress_loop, daemon=True)
            ticker.start()
            previous = {}
            if threading.current_thread() is threading.main_thread():
                for sig in (signal.SIGINT, signal.SIGTERM):
                    previous[sig] = signal.getsignal(sig)
                    signal.signal(sig, lambda *_: self.stop.set())
            session_client = None
            try:
                pending = [
                    r
                    for r in self.repo.runs()
                    if r["status"] not in TERMINAL
                    or (
                        r["status"] == "execution_failed"
                        and r.get("attempt", 1) < self.config["run"]["max_attempts"]
                        and r.get("error_code")
                        in {
                            "provider_task_failed",
                            "network_error",
                            "rate_limited",
                            "platform_error",
                            "business_error",
                            "submission_rejected",
                        }
                    )
                    or (
                        r["status"] == "execution_completed"
                        and r.get("business_turns")
                        and (
                            not r.get("evaluation")
                            or r.get("evaluation_status") == "evaluation_error"
                        )
                    )
                ]
                self.logger.info(
                    "独立运行 %s；并发设置=%s；实际并发上限=%s；同一案例内轮次保持顺序",
                    len(pending),
                    self.config["run"]["max_active_jobs"],
                    self.worker_count(len(pending)),
                )
                if pending and not self.fixture:
                    session_client = self.factory(CaseSpec(**pending[0]["case"]))
                    self._auth(session_client, session_client.check_auth)
                    try:
                        check_research_access(session_client)
                    except EvalError as error:
                        if error.code in {"credits_exhausted", "billing_blocked"}:
                            self._resource_block = error.code
                        raise
                    self._batch_keeper = SessionKeeper(
                        session_client, self.config["session"], self.logger
                    )
                    self._batch_keeper.start()
                # Unknown submissions are a batch-wide barrier until resolved.
                pending.sort(key=lambda r: r["status"] not in REMOTE_UNRESOLVED)
                unresolved = [r for r in pending if r["status"] in REMOTE_UNRESOLVED]
                self._execute_group(unresolved)
                pending = [r for r in pending if r not in unresolved]
                random.Random(self.config["run"]["seed"]).shuffle(pending)
                if not self._stopping():
                    self._execute_group(pending)
            finally:
                self.stop.set()
                if self._batch_keeper:
                    self._batch_keeper.close()
                    self._batch_keeper = None
                if session_client:
                    session_client.close()
                ticker.join(timeout=5)
                for sig, handler in previous.items():
                    signal.signal(sig, handler)
                self._progress(final=True)
        return directory

    def _execute_group(self, records: list[dict]) -> None:
        if not records or self._stopping():
            return
        with ThreadPoolExecutor(max_workers=self.worker_count(len(records))) as pool:
            futures = []
            seen_bases = set()
            unique = []
            for r in records:
                base = r.get("base_run_ref", r["run_ref"])
                if base not in seen_bases:
                    unique.append(r)
                    seen_bases.add(base)
            records = unique
            for batch_start in range(0, len(records), self.config["run"]["batch_size"]):
                batch = records[batch_start : batch_start + self.config["run"]["batch_size"]]
                if not self.fixture:
                    preflight = self.factory(CaseSpec(**batch[0]["case"]))
                    try:
                        check_research_access(preflight)
                    except EvalError as error:
                        if error.code in {"credits_exhausted", "billing_blocked"}:
                            self.stop.set()
                            self.logger.warning("暂停新批次：%s；未重复业务提交", error.code)
                            self._resource_block = error.code
                            break
                        raise
                    finally:
                        preflight.close()
                futures = []
                self.logger.info(
                    "开始批次 %s；独立案例数=%s",
                    batch_start // self.config["run"]["batch_size"] + 1,
                    len(batch),
                )
                for record in batch:
                    if self._stopping():
                        break
                    try:
                        futures.append(pool.submit(self._case_with_retries, record["run_ref"]))
                    except RuntimeError:
                        self.logger.error("工作线程创建失败，保留检查点")
                        self.stop.set()
                        break
                for future in as_completed(futures):
                    try:
                        future.result()
                    except Exception as error:
                        self.logger.error("案例工作线程异常：%s", type(error).__name__)
                unresolved = [r for r in self.repo.runs() if r["status"] in REMOTE_UNRESOLVED]
                # Reattach known accepted tasks; this is recovery of an existing
                # submission, not another business execution or another attempt.
                for cycle in range(3):
                    recoverable = [
                        r
                        for r in unresolved
                        if r.get("error_code") not in {"submit_unknown", "creation_unknown"}
                        and r.get("conversation_id")
                    ]
                    if not recoverable or self._stopping():
                        break
                    if (
                        time.monotonic() - self.started
                        >= self.config["run"]["max_wall_time_seconds"]
                    ):
                        break
                    self.logger.warning(
                        "重新核验已知远端运行 %s 个（恢复轮%s，不重新提交）",
                        len(recoverable),
                        cycle + 1,
                    )
                    if self.stop.wait(
                        self.config["http"]["poll_interval_seconds"] if not self.fixture else 0
                    ):
                        break
                    recovered = [
                        pool.submit(self._case_with_retries, r["run_ref"]) for r in recoverable
                    ]
                    for future in as_completed(recovered):
                        try:
                            future.result()
                        except Exception as error:
                            self.logger.error("状态恢复异常：%s", type(error).__name__)
                    unresolved = [r for r in self.repo.runs() if r["status"] in REMOTE_UNRESOLVED]
                if unresolved:
                    self.logger.warning(
                        "仍有%s个远端状态未确认的运行；不启动下一批，避免超出活动任务上限",
                        len(unresolved),
                    )
                    self.stop.set()
                if self._stopping():
                    break

    def _case_with_retries(self, run_ref: str) -> None:
        record = self.repo.get(run_ref)
        base = record.get("base_run_ref", run_ref)
        related = [r for r in self.repo.runs() if r.get("base_run_ref", r["run_ref"]) == base]
        completed = next((r for r in related if r["status"] == "execution_completed"), None)
        if completed:
            if completed.get("business_turns") and (
                not completed.get("evaluation")
                or completed.get("evaluation_status") == "evaluation_error"
            ):
                self._case(completed["run_ref"])
            return
        record = max(related, key=lambda r: r.get("attempt", 1))
        while not self._stopping():
            if record["status"] != "execution_failed":
                self._case(record["run_ref"])
            record = self.repo.get(record["run_ref"])
            if record["status"] == "execution_completed":
                for _ in range(2):
                    if not record.get("business_turns"):
                        break
                    if (
                        record.get("evaluation")
                        and record.get("evaluation_status") != "evaluation_error"
                    ):
                        break
                    if self._stopping():
                        break
                    self.logger.info("补采/复评 %s；复用提交意图，不重跑业务", record["run_ref"])
                    self._case(record["run_ref"])
                    record = self.repo.get(record["run_ref"])
                record["case_outcome"] = "execution_succeeded"
                self.repo.put(record)
                return
            retryable = record["status"] == "execution_failed" and record.get("error_code") in {
                "provider_task_failed",
                "network_error",
                "rate_limited",
                "platform_error",
                "business_error",
                "submission_rejected",
            }
            attempt = record.get("attempt", 1)
            if not retryable or attempt >= self.config["run"]["max_attempts"]:
                record["retry_decision"] = "attempt_limit" if retryable else "not_safe_to_resubmit"
                self.repo.put(record)
                return
            if self.stop.wait(
                self.config["run"]["retry_backoff_seconds"] if not self.fixture else 0
            ):
                return
            next_ref = f"{base}-a{attempt + 1:02}"
            new = {
                k: v
                for k, v in record.items()
                if k
                in {
                    "case",
                    "case_id",
                    "family",
                    "title",
                    "request_mode",
                    "repeat",
                    "trace_source",
                    "workspace_isolation",
                }
            }
            new.update(
                run_ref=next_ref,
                base_run_ref=base,
                attempt=attempt + 1,
                status="planned",
                artifact_status="pending",
                evaluation_status="pending",
                step_index=0,
                business_turns=[],
                collection_turns=[],
                confirmed_mode=None,
                created_at=utcnow(),
                artifact_namespace=f"eval-runs/{self.repo.directory.name}/{next_ref}/",
                retry_of=record["run_ref"],
            )
            self.repo.put(new)
            self.logger.info(
                "确认执行失败后重试 %s：第%s/%s次；首轮结果保留",
                base,
                attempt + 1,
                self.config["run"]["max_attempts"],
            )
            record = new

    def _progress_loop(self) -> None:
        while not self.stop.wait(self.config["reporting"]["progress_interval_seconds"]):
            self._stopping()
            self._progress()

    def _progress(self, final: bool = False) -> None:
        if not self._progress_lock.acquire(blocking=False):
            return
        try:
            from ..reporting.builder import ReportBuilder

            rows = self.repo.runs()
            done = sum(r["status"] in TERMINAL for r in rows)
            self.logger.info(
                "进度 %s/%s；已预留消息 %s；当前阶段=%s",
                done,
                len(rows),
                self.repo.message_count(),
                "结束检查" if final else "运行",
            )
            manifest_path = self.repo.directory / "manifest.json"
            manifest = json.loads(manifest_path.read_text())
            manifest.update(
                status="completed" if done == len(rows) else "paused" if final else "running",
                updated_at=utcnow(),
                reserved_messages=self.repo.message_count(),
                resource_block=getattr(self, "_resource_block", None),
            )
            write_json(manifest_path, manifest)
            now = time.monotonic()
            if (
                final
                or now - self._last_health >= self.config["reporting"]["health_interval_seconds"]
            ):
                from .health import health_snapshot

                snapshot = health_snapshot(rows, manifest)
                write_json(self.repo.directory / "health.json", snapshot)
                with (self.repo.directory / "health.jsonl").open("a") as handle:
                    handle.write(json.dumps(snapshot, ensure_ascii=False) + "\n")
                self._last_health = now
                self.logger.info(
                    "半小时自检：基础案例=%s，成功=%s，待确认远端=%s",
                    snapshot["base_cases"],
                    snapshot["successful_cases"],
                    snapshot["remote_unknown"],
                )
            ReportBuilder(self.repo.directory).build(site=self.config["reporting"]["build_site"])
            if final:
                from ..evaluation.review import export_reviews

                export_reviews(self.repo.directory, self.repo.directory / "review-template.json")
        except Exception as error:
            if self.logger:
                self.logger.warning("进度报告暂未更新: %s", type(error).__name__)
        finally:
            self._progress_lock.release()

    def _auth(self, client, action):
        started = time.monotonic()
        while True:
            if self._stopping():
                raise EvalError("local_stop", "本地执行已暂停，远端状态需要核验")
            try:
                return action()
            except EvalError as error:
                if error.code not in {
                    "auth_required",
                    "missing_credentials",
                    "invalid_credentials",
                }:
                    raise
                if not self.config["session"]["wait_for_credentials"]:
                    raise
                if time.monotonic() - started > self.config["session"]["credential_wait_seconds"]:
                    raise EvalError("auth_required", "等待本地凭证更新超时") from None
                self.logger.warning("等待本地会话文件更新；任务与进度已保留")
                if self.stop.wait(self.config["session"]["credential_poll_seconds"]):
                    raise EvalError("local_stop", "本地暂停")

    def _workspace(self, client) -> str:
        with self._workspace_lock:
            if self._workspace_cache:
                return self._workspace_cache
            workspace = self.settings.secrets.workspace_id
            available = self._auth(client, client.list_workspaces)
            ids = {w.get("id") for w in available}
            if workspace:
                if workspace not in ids:
                    raise EvalError("workspace_unavailable", "配置的研究空间不可用")
                self._workspace_cache = workspace
                return workspace
            if len(ids) == 1:
                self._workspace_cache = next(iter(ids))
                return self._workspace_cache
            raise EvalError("workspace_required", "存在多个研究空间，请本地配置 API_WORKSPACE_ID")

    def _case(self, run_ref: str) -> None:
        if self._stopping():
            return
        record = self.repo.get(run_ref)
        case = CaseSpec(**record["case"])
        if (
            case.data_mode == "live"
            and case.steps
            and self.config["monitoring"]["execution_mode"] != "client_scheduled"
        ):
            record.update(
                status="invalid_case", error_code="live_monitor_requires_client_scheduled"
            )
            self.repo.put(record)
            return
        client = self.factory(case)
        keeper = (
            SessionKeeper(client, self.config["session"], self.logger)
            if not self.fixture and not self._batch_keeper
            else None
        )
        try:
            self._auth(client, client.check_auth)
            workspace = self._workspace(client)
            if keeper:
                keeper.start()
            self.logger.info("开始 %s / %s / 模式=%s", run_ref, case.family, record["request_mode"])
            steps = case.turns()
            for step_index in range(record["step_index"], len(steps)):
                step = steps[step_index]
                prompt = step["prompt"]
                condition = step.get("condition", self.config["run"]["condition"])
                record["_active_mode"] = step.get("mode", record["request_mode"])
                history_start = step.get("history_start", 0)
                if step.get("reset_conversation") and not self.repo.intent(
                    f"{run_ref}:business:{step_index}"
                ):
                    record["conversation_id"] = None
                existing_intent = self.repo.intent(f"{run_ref}:business:{step_index}")
                if step_index and condition != "same_conversation":
                    if not existing_intent:
                        record["conversation_id"] = None
                    if condition == "fresh_full_history":
                        prompt = (
                            "以下为此前逐轮公开输入与回答，请结合本轮更新。\n"
                            + "\n\n".join(
                                "输入：" + steps[t["step"]]["prompt"] + "\n回答：" + t["text"]
                                for t in record["business_turns"]
                                if t["step"] >= history_start
                            )
                            + "\n\n本轮："
                            + prompt
                        )
                if (
                    step_index
                    and not self.fixture
                    and self.config["monitoring"]["execution_mode"] == "client_scheduled"
                ):
                    due = record.get("next_due_epoch", time.time())
                    delay = max(0, due - time.time())
                    self.logger.info("%s 等待下一次研究更新", run_ref)
                    if self.stop.wait(delay):
                        raise EvalError("local_stop", "本地暂停")
                if not record.get("conversation_id"):
                    if record.get("conversation_creation_unknown"):
                        allocated = record.get("preallocated_conversation_id")
                        if not allocated:
                            raise EvalError("creation_unknown", "缺少可核验的会话标识")
                        try:
                            recovered = self._auth(
                                client, lambda: client.get_conversation(allocated)
                            )
                        except EvalError:
                            raise EvalError(
                                "creation_unknown", "保留创建意图等待远端核验"
                            ) from None
                        record.update(
                            conversation_id=recovered["id"], conversation_creation_unknown=False
                        )
                        record.pop("preallocated_conversation_id", None)
                        self.repo.put(record)
                if not record.get("conversation_id"):
                    allocated = record.get("preallocated_conversation_id") or uuid.uuid4().hex
                    record.update(
                        status="submitting",
                        conversation_creation_unknown=True,
                        preallocated_conversation_id=allocated,
                    )
                    self.repo.put(record)
                    try:
                        conversation = self._auth(
                            client, lambda: client.create_conversation(workspace, allocated)
                        )
                    except EvalError as error:
                        if error.code not in {"network_error", "platform_error"}:
                            raise
                        try:
                            conversation = self._auth(
                                client, lambda: client.get_conversation(allocated)
                            )
                        except EvalError:
                            raise EvalError(
                                "creation_unknown", "会话创建返回不确定，保存预分配标识等待核验"
                            ) from None
                    record.update(
                        conversation_id=conversation["id"], conversation_creation_unknown=False
                    )
                    record.pop("preallocated_conversation_id", None)
                    self.repo.put(record)
                result = self._turn(client, record, workspace, prompt, step_index, "business")
                turn_dir = (
                    self.repo.directory / "cases" / run_ref / "turns" / f"business-{step_index:03}"
                )
                step_case = replace(
                    case,
                    as_of=step.get("as_of", case.as_of),
                    sources=step.get("sources", case.sources),
                )
                score = RuleEvaluator().evaluate(
                    step_case, result["text"], turn_dir, gold=step.get("gold", case.gold)
                )
                record["business_turns"].append(
                    {
                        **result,
                        "step": step_index,
                        "scores": score,
                        "condition": step.get("condition", self.config["run"]["condition"]),
                        "episode_step": step.get("episode_step", step_index),
                    }
                )
                record["confirmed_mode"] = result.get("confirmed_mode")
                record["step_index"] = step_index + 1
                if step_index + 1 < len(steps):
                    record["next_due_epoch"] = time.time() + float(
                        steps[step_index + 1].get("delay_seconds", 0)
                    )
                self.repo.put(record)
            record["status"] = "execution_completed"
            self.repo.put(record)
            final = record["business_turns"][-1]["text"]
            directory = self.repo.directory / "cases" / run_ref
            atomic_write(directory / "final_response.md", final, private=True)

            def readback(prompt: str, index: int) -> str:
                result = self._turn(client, record, workspace, prompt, index, "collection")
                record["collection_turns"].append({k: v for k, v in result.items() if k != "text"})
                self.repo.put(record)
                return result["text"]

            callback = readback if self.config["collection"]["artifact_readback"] else None
            artifacts = ArtifactCollector().collect(
                final,
                directory / "artifacts",
                callback,
                self.config["collection"]["max_readback_messages_per_case"],
                expected_namespace=record.get("artifact_namespace"),
            )
            record["artifact_status"] = (
                artifacts["status"]
                if artifacts["artifacts"]
                else "missing"
                if case.expected_artifacts
                else "not_required"
            )
            obtained = {
                Path(a.get("local_file", "")).suffix.lower()
                for a in artifacts["artifacts"]
                if a["status"] == "retrieved"
            }
            type_extensions = {
                "markdown_report": {".md"},
                "python_code": {".py"},
                "backtest_data": {".csv", ".json"},
            }
            missing = [
                t for t in case.expected_artifacts if not (type_extensions.get(t, set()) & obtained)
            ]
            record["delivery_check"] = {
                "expected_types": case.expected_artifacts,
                "missing_types": missing,
                "validation": "extension_presence_only_not_content_acceptance",
            }
            if missing:
                record["artifact_status"] = "partial" if obtained else "missing"
            evaluation_text = final
            for artifact in artifacts["artifacts"]:
                if (
                    artifact.get("local_file", "").endswith(".md")
                    and artifact["status"] == "retrieved"
                ):
                    evaluation_text += (
                        "\n\n" + (directory / "artifacts" / artifact["local_file"]).read_text()
                    )
            final_case = replace(
                case,
                as_of=steps[-1].get("as_of", case.as_of),
                sources=steps[-1].get("sources", case.sources),
            )
            record["evaluation"] = RuleEvaluator().evaluate(
                final_case, evaluation_text, directory, gold=steps[-1].get("gold", case.gold)
            )
            record["evaluation_status"] = (
                "needs_review" if record["evaluation"]["review_items"] else "rule_scored"
            )
            from ..evaluation.pipeline import apply_verification

            try:
                apply_verification(record, directory, self.config, online_sources=not self.fixture)
            except Exception as error:
                record["verification"] = {
                    "status": "evaluation_error",
                    "error_type": type(error).__name__,
                }
                record["evaluation_status"] = "evaluation_error"
            record["completed_at"] = utcnow()
            self.repo.put(record)
            self.logger.info(
                "完成 %s；交付状态=%s；复核状态=%s",
                run_ref,
                record["artifact_status"],
                record["evaluation_status"],
            )
        except EvalError as error:
            record["error_code"] = error.code
            if record.get("status") != "execution_completed":
                record["status"] = (
                    "execution_failed"
                    if error.code in {"provider_task_failed", "submission_rejected"}
                    else "skipped_budget"
                    if error.code == "message_budget"
                    else "submit_unknown"
                    if error.code in {"submit_unknown", "creation_unknown"}
                    else "client_deadline_reached_remote_unknown"
                    if error.code in {"task_deadline", "local_stop", "run_deadline"}
                    else "blocked_auth"
                    if error.code in {"auth_required", "missing_credentials"}
                    else "blocked_credits"
                    if error.code in {"credits_exhausted", "billing_blocked"}
                    else "terminal_unknown"
                    if record.get("conversation_id")
                    else "execution_failed"
                )
            else:
                record["artifact_status"] = "partial"
            self.repo.put(record)
            self.logger.warning("暂停 %s：%s；可在更新条件后恢复", run_ref, error.code)
            if error.code in {
                "auth_required",
                "missing_credentials",
                "invalid_credentials",
                "message_budget",
                "run_deadline",
                "credits_exhausted",
                "billing_blocked",
            }:
                if error.code in {"credits_exhausted", "billing_blocked"}:
                    self._resource_block = error.code
                self.stop.set()
        except Exception as error:
            previously_completed = record.get("status") == "execution_completed"
            record.update(
                status="execution_completed"
                if previously_completed
                else "terminal_unknown"
                if record.get("conversation_id")
                else "execution_failed",
                error_code=type(error).__name__,
            )
            if previously_completed:
                record.update(evaluation_status="evaluation_error", artifact_status="partial")
            self.repo.put(record)
            self.logger.error("任务 %s 异常：%s", run_ref, type(error).__name__)
        finally:
            if keeper:
                keeper.close()
            client.close()

    def _turn(
        self, client, record: dict, workspace: str, prompt: str, index: int, phase: str
    ) -> dict:
        if phase == "business" and record.get("artifact_namespace"):
            prompt += (
                "\n\n文件输出目录："
                + json.dumps(record["artifact_namespace"], ensure_ascii=False)
                + "\n本次研究如需生成文件，请仅写入该独立目录，保留要求的文件名；文件引用须使用该目录下的完整相对路径，避免覆盖其他研究。"
            )
        key = f"{record['run_ref']}:{phase}:{index}"
        intent = self.repo.reserve(
            {
                "id": key,
                "run_ref": record["run_ref"],
                "phase": phase,
                "message_id": uuid.uuid4().hex,
                "conversation_id": record["conversation_id"],
                "prompt_hash": hashlib.sha256(prompt.encode()).hexdigest(),
                "attempted": False,
                "created_at": utcnow(),
            },
            self.config["run"]["max_user_messages"],
        )
        if intent["prompt_hash"] != hashlib.sha256(prompt.encode()).hexdigest():
            raise EvalError("intent_mismatch", "续跑输入与原提交不一致，请核验实验记录")
        cid = intent["conversation_id"]
        directory = (
            self.repo.directory / "cases" / record["run_ref"] / "turns" / f"{phase}-{index:03}"
        )
        collector = EventCollector(directory, self.redactor)
        started = time.monotonic()
        deadline = started + self.config["http"]["task_deadline_seconds"]

        def consume(stream):
            collector.begin_connection()
            last_saved = time.monotonic()
            try:
                for event in stream:
                    collector.consume(event, cid)
                    if (
                        time.monotonic() - last_saved
                        > self.config["reporting"]["progress_interval_seconds"]
                    ):
                        collector.save()
                        last_saved = time.monotonic()
                    if self._stopping():
                        raise EvalError("local_stop", "本地暂停")
                    if time.monotonic() > deadline:
                        raise EvalError("task_deadline", "到达任务本地等待上限")
            finally:
                if hasattr(stream, "close"):
                    stream.close()
                collector.save()

        if not intent["attempted"] or intent.get("rejected_auth"):
            self._auth(client, client.check_auth)
            if time.monotonic() - self.started > self.config["run"]["max_wall_time_seconds"]:
                raise EvalError("run_deadline", "到达实验本地时间预算")
            if self._stopping():
                raise EvalError("local_stop", "本地暂停")
            intent.update(attempted=True, rejected_auth=False)
            self.repo.update_intent(intent)
            if phase == "business":
                record["status"] = "submitting"
                self.repo.put(record)
            try:
                consume(
                    client.stream(
                        cid,
                        message_id=intent["message_id"],
                        prompt=prompt,
                        mode=record.get("_active_mode", record["request_mode"]),
                        workspace_id=workspace,
                    )
                )
            except EvalError as error:
                if error.code == "auth_required":
                    intent["rejected_auth"] = True
                    self.repo.update_intent(intent)
                    self._auth(client, client.check_auth)
                    return self._turn(client, record, workspace, prompt, index, phase)
                if error.code == "rate_limited":
                    snapshot = self._auth(client, lambda: client.get_messages(cid))
                    if not any(m.get("id") == intent["message_id"] for m in snapshot["messages"]):
                        intent["confirmed_rejected"] = True
                        self.repo.update_intent(intent)
                        raise EvalError(
                            "submission_rejected", "限流明确拒绝且快照不存在原消息"
                        ) from None
                if error.code not in {"stream_interrupted", "stream_reconnect", "network_error"}:
                    raise
        while True:
            snapshot = self._auth(client, lambda: client.get_messages(cid))
            if not any(m.get("id") == intent["message_id"] for m in snapshot["messages"]):
                raise EvalError("submit_unknown", "无法确认原消息是否被接受，停止重复提交")
            message = assistant_after(snapshot, intent["message_id"])
            if message and message.get("status") == "completed":
                collector.apply_message(message, cid)
                self._collect_details(client, collector, cid, message)
                summary = collector.save()
                text = self.redactor.text(collector.text)
                atomic_write(directory / "final_response.md", text, private=True)
                intent.update(completed=True, completed_at=utcnow())
                self.repo.update_intent(intent)
                return {
                    "text": text,
                    "conversation_id": cid,
                    "message_id": collector.message_id,
                    "user_message_id": intent["message_id"],
                    "confirmed_mode": collector.confirmed_mode,
                    "requested_mode": record.get("_active_mode", record["request_mode"]),
                    "duration_seconds": time.monotonic() - started,
                    "trace": summary,
                }
            if message and message.get("status") in {"failed", "rejected", "canceled"}:
                resource_error = message_billing_error(message)
                if resource_error:
                    write_json(
                        directory / "terminal_failure.json",
                        {
                            "category": resource_error,
                            "provider_code": message.get("metadata", {}).get("errorCode"),
                            "status": message["status"],
                        },
                    )
                    raise EvalError(resource_error, "账号积分服务受限，暂停批次并保留断点")
                raise EvalError("provider_task_failed", "平台任务未正常完成")
            if self._stopping():
                raise EvalError("local_stop", "本地暂停")
            if time.monotonic() > deadline:
                raise EvalError("task_deadline", "任务等待上限已达到，远端状态未确认")
            if phase == "business":
                record["status"] = "running"
                self.repo.put(record)
            try:
                consume(client.stream(cid))
            except EvalError as error:
                if error.code not in {
                    "stream_interrupted",
                    "stream_reconnect",
                    "network_error",
                    "auth_required",
                }:
                    raise
            self.stop.wait(self.config["http"]["poll_interval_seconds"] if not self.fixture else 0)

    def _collect_details(self, client, collector: EventCollector, cid: str, message: dict) -> None:
        queue = deque([(cid, message, 0)])
        seen = set()
        scheduled = {cid}
        while queue and len(seen) < self.config["collection"]["max_subtasks"] + 1:
            current, msg, depth = queue.popleft()
            if (current, msg.get("id")) in seen:
                continue
            seen.add((current, msg.get("id")))
            if msg.get("metadata", {}).get("hasProcessDetails"):
                try:
                    detail = self._auth(
                        client, lambda: client.get_message_detail(current, msg["id"])
                    )
                    msg = dict(msg, parts=detail.get("parts", msg.get("parts", [])))
                except EvalError as error:
                    self.logger.warning("部分过程详情不可用: %s", error.code)
            collector.apply_message(msg, current, root=current == cid)
            if (
                not self.config["collection"]["include_subtasks"]
                or depth >= self.config["collection"]["max_subtask_depth"]
            ):
                continue
            for part in msg.get("parts", []):
                data = part.get("data", {}) if part.get("type") == "data-tool-presentation" else {}
                content = data.get("content", {})
                if not isinstance(content, dict):
                    continue
                reference = (
                    content.get("reference", {}) if content.get("kind") == "subagent" else {}
                )
                child = reference.get("conversationId")
                if (
                    child
                    and child not in scheduled
                    and len(scheduled) < self.config["collection"]["max_subtasks"] + 1
                ):
                    scheduled.add(child)
                    try:
                        snap = self._auth(client, lambda: client.get_messages(child))
                        for m in snap["messages"]:
                            if m.get("role") == "assistant":
                                queue.append((child, m, depth + 1))
                    except EvalError as error:
                        self.logger.warning("部分子任务记录不可用: %s", error.code)
        if self.config["collection"]["read_tool_details"]:
            deferred = [
                c for c in collector.calls.values() if isinstance(c.get("deferredDetails"), dict)
            ]
            for call in deferred[: self.config["collection"]["max_tool_details"]]:
                result_id = call["deferredDetails"].get("resultId")
                if result_id:
                    try:
                        data = self._auth(
                            client,
                            lambda: client.get_tool_result(call["conversation_id"], result_id),
                        )
                        write_json(
                            collector.directory
                            / "tool_details"
                            / (hashlib.sha256(result_id.encode()).hexdigest()[:16] + ".json"),
                            self.redactor.clean(data),
                        )
                    except EvalError as error:
                        self.logger.warning("部分结果明细不可用: %s", error.code)
