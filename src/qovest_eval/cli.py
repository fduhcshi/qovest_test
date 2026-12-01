from __future__ import annotations

import argparse
import getpass
import json
import platform
import sys
import time
from dataclasses import replace
from pathlib import Path

from .datasets.loaders import generate_live_cases, load_cases, save_cases
from .datasets.training import export_training
from .evaluation.review import export_reviews, import_reviews
from .evaluation.rules import RuleEvaluator
from .evaluation.statistics import paired_bootstrap
from .integrations.fixture import fixture_factory
from .integrations.qovest_client import QovestClient
from .models import CaseSpec, EvalError, atomic_write, slug, write_json
from .reporting.builder import ReportBuilder, summarize
from .repository import Repository
from .runner.coordinator import RunCoordinator
from .security import Redactor, configure_logger
from .settings import ROOT, load_settings, merge, parse_concurrency


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="金融智能体的业务交付与算法可靠性评测；默认只生成离线计划"
    )
    p.add_argument("--config", help="可选YAML覆盖；也可放在子命令后")
    sub = p.add_subparsers(dest="command")

    def run_options(s):
        s.add_argument("--online", action="store_true", default=None)
        s.add_argument("--dataset")
        s.add_argument("--mode", choices=["auto", "light", "standard", "deep"])
        s.add_argument("--compare-modes", action="store_true")
        s.add_argument("--max-cases", type=int)
        s.add_argument("--max-user-messages", type=int)
        s.add_argument("--repetitions", type=int)
        s.add_argument(
            "--max-active-jobs",
            type=parse_concurrency,
            help="all=所有独立运行同时启动；整数=并发上限，续跑时也可调整",
        )
        s.add_argument(
            "--condition", choices=["same_conversation", "fresh_full_history", "latest_only"]
        )
        s.add_argument("--experiment-id")
        s.add_argument("--case-id")
        s.add_argument("--fixture-set", default="examples/traces/fixtures.json")
        s.add_argument("--clear-stop", action="store_true", help="续跑时显式清除本地停止标志")

    for name in ("plan", "run", "replay", "resume", "collect"):
        run_options(sub.add_parser(name))
    doctor = sub.add_parser("doctor")
    doctor.add_argument("--online", action="store_true")
    auth = sub.add_parser("auth").add_subparsers(dest="action", required=True)
    auth.add_parser("import")
    dataset = sub.add_parser("dataset").add_subparsers(dest="action", required=True)
    validate = dataset.add_parser("validate")
    validate.add_argument("--dataset")
    generate = dataset.add_parser("generate")
    generate.add_argument(
        "--family", choices=["all", "report", "backtest", "monitor", "futures"], default="all"
    )
    generate.add_argument("--count", type=int, default=100)
    generate.add_argument("--as-of", required=True)
    generate.add_argument("--output", default="data/generated/cases.jsonl")
    suite = dataset.add_parser("research40")
    suite.add_argument("--as-of", required=True)
    suite.add_argument("--output", default="data/research40")
    for name in ("status", "score", "report", "compare", "cancel"):
        sp = sub.add_parser(name)
        sp.add_argument("--experiment-id", required=True)
        if name == "status":
            sp.add_argument("--watch", action="store_true")
        if name == "compare":
            sp.add_argument("--left", default="standard", choices=["light", "standard", "deep"])
            sp.add_argument("--right", default="deep", choices=["light", "standard", "deep"])
    review = sub.add_parser("review").add_subparsers(dest="action", required=True)
    for name in ("export", "import"):
        sp = review.add_parser(name)
        sp.add_argument("--experiment-id", required=True)
        sp.add_argument("--path")
    training = sub.add_parser("training").add_subparsers(dest="action", required=True)
    sp = training.add_parser("prepare")
    sp.add_argument("--output", default="data/independent_training")
    sp = training.add_parser("fit")
    sp.add_argument("--training-config", required=True)
    sp = training.add_parser("export")
    sp.add_argument("--split", default="train")
    sp.add_argument("--dataset")
    sp.add_argument("--output", default="outputs/training/tasks.jsonl")
    process = sub.add_parser("process").add_subparsers(dest="action", required=True)
    for name in ("status", "stop"):
        sp = process.add_parser(name)
        sp.add_argument("--job-id", required=True)
    monitor = sub.add_parser("monitor").add_subparsers(dest="action", required=True)
    run_options(monitor.add_parser("tick"))
    sp = monitor.add_parser("status")
    sp.add_argument("--experiment-id", required=True)
    return p


def _config_arg(argv: list[str]) -> tuple[str | None, list[str]]:
    config = None
    remaining = []
    i = 0
    while i < len(argv):
        if argv[i] == "--config":
            if i + 1 >= len(argv):
                raise ValueError("--config 缺少路径")
            config = argv[i + 1]
            i += 2
        elif argv[i].startswith("--config="):
            config = argv[i].split("=", 1)[1]
            i += 1
        else:
            remaining.append(argv[i])
            i += 1
    return config, remaining


def _overrides(args) -> dict:
    out = {}
    for key, field in (
        ("max_cases", "max_cases"),
        ("max_user_messages", "max_user_messages"),
        ("repetitions", "repetitions"),
        ("max_active_jobs", "max_active_jobs"),
        ("mode", "selected_mode"),
        ("dataset", "dataset_path"),
        ("online", "online"),
        ("condition", "condition"),
    ):
        value = getattr(args, key, None)
        if value is not None:
            out[field] = value
    return {"run": out} if out else {}


def _experiment(settings, experiment_id) -> Path:
    if not experiment_id:
        raise EvalError("experiment_required", "请指定 --experiment-id")
    path = settings.path(settings.config["run"]["output_dir"]) / slug(experiment_id)
    if not (path / "manifest.json").exists():
        raise EvalError("missing_experiment", "未找到实验清单")
    return path


def _print(value):
    print(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), flush=True)


def _run(settings, args, command) -> int:
    fixture = command == "replay"
    resume = command == "resume"
    directory = None
    if command in {"resume", "collect"}:
        directory = _experiment(settings, args.experiment_id)
        if args.clear_stop:
            (directory / "STOP").unlink(missing_ok=True)
        manifest = json.loads((directory / "manifest.json").read_text())
        fixture = manifest["trace_source"] == "fixture"
        # Provenance is frozen; explicit operational overrides are validated again.
        saved = merge(manifest["config"], _overrides(args))
        if (
            any(
                getattr(args, k, None) is not None
                for k in ("mode", "dataset", "repetitions", "condition")
            )
            or args.compare_modes
        ):
            raise EvalError(
                "resume_design_change", "续跑不能改变模式、数据、重复次数或持续研究条件，请新建实验"
            )
        settings = replace(settings, config=saved)
        cases = [CaseSpec(**r["case"]) for r in Repository(directory).runs()]
    else:
        cases = load_cases(settings.path(settings.config["run"]["dataset_path"]))
    if getattr(args, "case_id", None):
        cases = [c for c in cases if c.case_id == args.case_id]
    if not cases:
        raise EvalError("empty_cases", "没有匹配的任务")
    modes = ["light", "standard", "deep"] if args.compare_modes else None
    coordinator = RunCoordinator(
        settings, lambda case: QovestClient(settings, coordinator.redactor), fixture=fixture
    )
    if fixture:
        coordinator.factory = fixture_factory(
            settings, coordinator.redactor, settings.path(args.fixture_set)
        )
    if command == "plan" or (not fixture and not settings.config["run"]["online"]):
        _print(coordinator.plan(cases, modes))
        return 0
    if command == "collect":
        coordinator.repo = Repository(directory)
        coordinator.logger = configure_logger(directory / "run.log", coordinator.redactor)
        coordinator.started = time.monotonic()
        with coordinator.repo.worker_lock():
            for r in coordinator.repo.runs():
                if r["status"] == "execution_completed" and r.get("artifact_status") not in {
                    "retrieved",
                    "not_required",
                }:
                    coordinator._case(r["run_ref"])
            coordinator._progress(final=True)
        _print(
            {
                "experiment_id": directory.name,
                "operation": "collect",
                "message": "只补采执行完成的交付物",
            }
        )
        return 0
    directory = coordinator.execute(
        cases, experiment_id=args.experiment_id, modes=modes, resume=resume
    )
    manifest = json.loads((directory / "manifest.json").read_text())
    _print(
        {
            "experiment_id": directory.name,
            "status": manifest["status"],
            "trace_source": manifest["trace_source"],
            "output_directory": str(directory),
        }
    )
    records = Repository(directory).runs()
    groups = {}
    for record in records:
        groups.setdefault(record.get("base_run_ref", record["run_ref"]), []).append(record)
    return (
        0
        if manifest["status"] == "completed"
        and all(
            any(
                r["status"] == "execution_completed"
                and r.get("evaluation_status") != "evaluation_error"
                for r in attempts
            )
            for attempts in groups.values()
        )
        else 2
    )


def main(argv: list[str] | None = None) -> int:
    try:
        config, values = _config_arg(list(sys.argv[1:] if argv is None else argv))
        args = parser().parse_args(values)
        command = args.command or "plan"
        settings = load_settings(config, overrides=_overrides(args))
        if command in {"plan", "run", "replay", "resume", "collect"}:
            if not args.command:
                args = parser().parse_args(["plan"])
            return _run(settings, args, command)
        if command == "doctor":
            result = {
                "python": platform.python_version(),
                "python_supported": sys.version_info >= (3, 10),
                "default_config_loaded": True,
                "external_llm_required": False,
                "online_checked": False,
                "credential_configured": bool(
                    settings.secrets.cookie or settings.secrets.cookie_file
                ),
            }
            if args.online:
                client = QovestClient(settings, Redactor([settings.secrets.cookie]))
                try:
                    result.update(
                        online_checked=True,
                        auth=client.check_auth(),
                        available_workspaces=len(client.list_workspaces()),
                    )
                finally:
                    client.close()
            _print(result)
            return 0
        if command == "auth":
            if settings.secrets.cookie:
                raise EvalError(
                    "credential_conflict", "请先清空本地 API_COOKIE，改用 AUTH_COOKIE_FILE"
                )
            path = settings.secrets.cookie_file or ROOT / ".private/session.cookies"
            path = path.resolve()
            if path.is_relative_to(ROOT) and not path.is_relative_to(ROOT / ".private"):
                raise EvalError(
                    "unsafe_credential_path", "项目内会话文件必须放在被忽略的 .private/ 目录"
                )
            if not sys.stdin.isatty():
                raise EvalError("interactive_required", "请在本地终端前台运行 auth import")
            cookie = getpass.getpass("粘贴本地会话 Cookie（不会显示）：").strip()
            if not cookie or "\n" in cookie or "=" not in cookie:
                raise EvalError("invalid_credentials", "会话格式无效")
            atomic_write(path, cookie + "\n", private=True)
            if not settings.secrets.cookie_file:
                env = ROOT / ".env"
                text = env.read_text() if env.exists() else ""
                lines = [
                    line
                    for line in text.splitlines()
                    if not line.strip().startswith("AUTH_COOKIE_FILE=")
                ]
                atomic_write(
                    env,
                    "\n".join(lines) + "\nAUTH_COOKIE_FILE=.private/session.cookies\n",
                    private=True,
                )
            _print(
                {
                    "status": "saved_locally",
                    "message": "凭证已保存在被忽略的本地文件，可用相同命令更新",
                }
            )
            return 0
        if command == "dataset":
            if args.action == "research40":
                from .datasets.research40 import build_suite

                _print(build_suite(settings.path(args.output), args.as_of))
            elif args.action == "validate":
                cases = load_cases(
                    settings.path(args.dataset or settings.config["run"]["dataset_path"])
                )
                _print(
                    {
                        "valid": True,
                        "base_cases": len(cases),
                        "business_steps": sum(len(c.turns()) for c in cases),
                    }
                )
            else:
                families = (
                    ["report", "backtest", "monitor", "futures"]
                    if args.family == "all"
                    else [args.family]
                )
                cases = [
                    c
                    for family in families
                    for c in generate_live_cases(
                        family, args.count, settings.config["run"]["seed"], args.as_of
                    )
                ]
                path = settings.path(args.output)
                save_cases(path, cases)
                _print(
                    {
                        "generated": len(cases),
                        "output": str(path),
                        "status": "task_definitions_only_no_results",
                    }
                )
            return 0
        if command == "training":
            if args.action == "prepare":
                from .training.data import build_data

                _print(build_data(settings.path(args.output), settings.config["run"]["seed"]))
                return 0
            if args.action == "fit":
                from .training.engine import train

                _print(train(settings.path(args.training_config)))
                return 0
            cases = load_cases(
                settings.path(args.dataset or settings.config["run"]["dataset_path"])
            )
            count = export_training(cases, settings.path(args.output), args.split)
            _print({"exported_tasks": count, "status": "targets_and_training_not_executed"})
            return 0
        if command == "process":
            from .launcher import inspect_job, stop_job

            _print(inspect_job(args.job_id) if args.action == "status" else stop_job(args.job_id))
            return 0
        if command == "monitor" and args.action == "tick":
            if not args.case_id:
                raise EvalError("case_required", "请指定监控 case-id")
            return _run(settings, args, "run")
        directory = _experiment(settings, args.experiment_id)
        if command == "cancel":
            atomic_write(directory / "STOP", "operator_requested_stop\n", private=True)
            rows = Repository(directory).runs()
            manifest = json.loads((directory / "manifest.json").read_text())
            outcomes = []
            if manifest["trace_source"] != "fixture":
                client = QovestClient(settings, Redactor([settings.secrets.cookie]))
                try:
                    for cid in dict.fromkeys(
                        r["conversation_id"] for r in rows if r.get("conversation_id")
                    ):
                        try:
                            ack = client.stop_conversation(cid)
                            snapshot = client.get_messages(cid)
                            active = any(
                                m.get("role") == "assistant"
                                and m.get("status")
                                in {"running", "pending", "streaming", "in_progress"}
                                for m in snapshot["messages"]
                            )
                            outcomes.append(
                                {
                                    "cancel_acknowledged": bool(ack.get("cancelConfirmed")),
                                    "active_in_snapshot": active,
                                }
                            )
                        except EvalError as error:
                            outcomes.append({"error_code": error.code, "remote_state": "unknown"})
                finally:
                    client.close()
            write_json(
                directory / "cancellation.json",
                {"outcomes": outcomes, "new_submissions_stopped": True},
            )
            _print(
                {
                    "new_submissions_stopped": True,
                    "conversations_checked": len(outcomes),
                    "results": outcomes,
                }
            )
            return (
                0
                if all(
                    not r.get("active_in_snapshot") and not r.get("error_code") for r in outcomes
                )
                else 2
            )
        if command == "status" or command == "monitor":
            while True:
                manifest = json.loads((directory / "manifest.json").read_text())
                _print(
                    {
                        "experiment_id": directory.name,
                        "status": manifest["status"],
                        "reserved_messages": Repository(directory).message_count(),
                        "rows": summarize(Repository(directory).runs()),
                    }
                )
                if not getattr(args, "watch", False) or manifest["status"] != "running":
                    break
                time.sleep(settings.config["reporting"]["progress_interval_seconds"])
            return 0
        if command == "score":
            repo = Repository(directory)
            with repo.worker_lock():
                for r in repo.runs():
                    case = CaseSpec(**r["case"])
                    for t in r.get("business_turns", []):
                        step = case.turns()[t["step"]]
                        current = replace(
                            case,
                            as_of=step.get("as_of", case.as_of),
                            sources=step.get("sources", case.sources),
                        )
                        t["scores"] = RuleEvaluator().evaluate(
                            current,
                            t["text"],
                            directory
                            / "cases"
                            / r["run_ref"]
                            / "turns"
                            / f"business-{t['step']:03}",
                            gold=step.get("gold", case.gold),
                        )
                    if r.get("business_turns") and r["status"] == "execution_completed":
                        step = case.turns()[-1]
                        current = replace(
                            case,
                            as_of=step.get("as_of", case.as_of),
                            sources=step.get("sources", case.sources),
                        )
                        text = r["business_turns"][-1]["text"]
                        artifact_dir = directory / "cases" / r["run_ref"] / "artifacts"
                        if (artifact_dir / "manifest.json").exists():
                            for artifact in json.loads(
                                (artifact_dir / "manifest.json").read_text()
                            )["artifacts"]:
                                if (
                                    artifact.get("local_file", "").endswith(".md")
                                    and artifact["status"] == "retrieved"
                                ):
                                    text += (
                                        "\n\n" + (artifact_dir / artifact["local_file"]).read_text()
                                    )
                        r["evaluation"] = RuleEvaluator().evaluate(
                            current,
                            text,
                            directory / "cases" / r["run_ref"],
                            gold=step.get("gold", case.gold),
                        )
                        from .evaluation.pipeline import apply_verification

                        frozen_config = json.loads((directory / "manifest.json").read_text())[
                            "config"
                        ]
                        apply_verification(
                            r,
                            directory / "cases" / r["run_ref"],
                            frozen_config,
                            online_sources=False,
                        )
                    repo.put(r)
            _print({"report": str(ReportBuilder(directory).build())})
            return 0
        if command == "report":
            with Repository(directory).worker_lock():
                _print({"report": str(ReportBuilder(directory).build())})
            return 0
        if command == "compare":
            result = paired_bootstrap(
                summarize(Repository(directory).runs()),
                args.left,
                args.right,
                seed=settings.config["run"]["seed"],
            )
            write_json(directory / "summaries" / "comparison.json", result)
            _print(result)
            return 0
        if command == "review":
            path = settings.path(args.path) if args.path else directory / "review-template.json"
            if args.action == "export":
                _print({"items": export_reviews(directory, path), "path": str(path)})
            else:
                _print({"accepted_labels": import_reviews(directory, path)})
            return 0
        raise EvalError("command_unknown", "命令未实现")
    except KeyboardInterrupt:
        print("本地操作已停止，请核验远端状态后续跑", file=sys.stderr)
        return 130
    except (EvalError, ValueError, OSError, KeyError, TypeError) as error:
        # External exceptions may contain secrets or URLs: never dump their raw content.
        code = error.code if isinstance(error, EvalError) else type(error).__name__
        message = (
            str(error)
            if isinstance(error, EvalError)
            else "配置、输入或本地文件不符合要求；请检查路径、字段与版本"
        )
        print(json.dumps({"error": code, "message": message}, ensure_ascii=False), file=sys.stderr)
        return 2
