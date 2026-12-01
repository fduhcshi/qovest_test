"""Small detached launcher with durable exit status. macOS/Linux only."""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path

from .models import slug, utcnow, write_json
from .settings import ROOT


def process_identity(pid: int) -> str | None:
    if pid <= 0:
        return ""
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart=,args="],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return None
    return result.stdout.strip() if result.returncode == 0 else ""


def job_path(job: str) -> Path:
    return ROOT / "outputs" / "launches" / (slug(job) + ".json")


def inspect_job(job: str) -> dict:
    data = json.loads(job_path(job).read_text())
    current = process_identity(data.get("pid", 0))
    data["process_verified"] = bool(current and current == data.get("process_identity"))
    data["verification_status"] = (
        "unavailable"
        if current is None
        else "matched"
        if data["process_verified"]
        else "not_matched"
    )
    if data["status"] == "running" and current is not None and not data["process_verified"]:
        data["status"] = "process_missing_exit_unknown"
    return data


def stop_job(job: str) -> dict:
    data = inspect_job(job)
    if not data["process_verified"] or data["status"] != "running":
        raise ValueError("PID无法核验或任务已结束；未发送信号")
    os.kill(data["pid"], signal.SIGTERM)
    return {"job_id": job, "signal": "SIGTERM", "remote_status": "本地停止不保证平台任务终止"}


def launch(args: list[str]) -> dict:
    if not args:
        args = ["plan"]
    job = "job-" + time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
    directory = ROOT / "outputs" / "launches"
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    log = directory / (job + ".log")
    write_json(
        job_path(job),
        {"job_id": job, "status": "starting", "created_at": utcnow(), "log": str(log)},
    )
    env = dict(os.environ, QOVEST_JOB_ID=job)
    with log.open("a") as out:
        proc = subprocess.Popen(
            [sys.executable, "-u", "-m", "qovest_eval.launcher", "worker", job, json.dumps(args)],
            cwd=ROOT,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    # Wait only for startup metadata, never for the actual evaluation.
    for _ in range(100):
        data = json.loads(job_path(job).read_text())
        if data["status"] != "starting":
            return data
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    return json.loads(job_path(job).read_text())


def worker(job: str, args: list[str]) -> int:
    data = json.loads(job_path(job).read_text())
    # The coordinator handles SIGTERM, persists progress and checks remote state on resume.
    proc = subprocess.Popen(
        [sys.executable, "-u", str(ROOT / "main.py"), *args], stdin=subprocess.DEVNULL
    )
    data.update(
        status="running",
        pid=proc.pid,
        supervisor_pid=os.getpid(),
        process_identity=process_identity(proc.pid),
        started_at=utcnow(),
    )
    write_json(job_path(job), data)
    code = proc.wait()
    data.update(
        status="completed" if code == 0 else "failed_or_paused",
        exit_code=code,
        finished_at=utcnow(),
    )
    write_json(job_path(job), data)
    return code


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "worker":
        return worker(sys.argv[2], json.loads(sys.argv[3]))
    p = argparse.ArgumentParser()
    p.add_argument("command", choices=["launch", "status", "stop"])
    p.add_argument("arguments", nargs=argparse.REMAINDER)
    args = p.parse_args()
    values = args.arguments[1:] if args.arguments[:1] == ["--"] else args.arguments
    try:
        data = (
            launch(values)
            if args.command == "launch"
            else inspect_job(values[0])
            if args.command == "status"
            else stop_job(values[0])
        )
        print(json.dumps(data, ensure_ascii=False, indent=2), flush=True)
        if args.command == "launch":
            import shlex

            print("查看日志: tail -f " + shlex.quote(data["log"]))
            print("检查状态: bash scripts/run.sh process status --job-id " + data["job_id"])
            print("停止任务: bash scripts/run.sh process stop --job-id " + data["job_id"])
        return 0
    except (ValueError, IndexError, OSError):
        print("后台任务操作失败，请检查本地运行编号与日志", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
