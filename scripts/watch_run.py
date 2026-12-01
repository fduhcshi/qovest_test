"""Independent half-hour server observer; it never submits or retries research."""

import argparse
import json
import time
from collections import Counter
from pathlib import Path

from qovest_eval.launcher import inspect_job
from qovest_eval.models import slug, utcnow, write_json
from qovest_eval.repository import Repository
from qovest_eval.settings import ROOT


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--experiment-id", required=True)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    directory = ROOT / "outputs" / slug(args.experiment_id)
    while True:
        manifest = json.loads((directory / "manifest.json").read_text())
        job = inspect_job(args.job_id)
        rows = Repository(directory).runs()
        bases = {r.get("base_run_ref", r["run_ref"]) for r in rows}
        snapshot = {
            "checked_at": utcnow(),
            "job_status": job["status"],
            "pid": job["pid"],
            "process_verified": job["process_verified"],
            "experiment_status": manifest["status"],
            "base_cases": len(bases),
            "attempts": len(rows),
            "successful_cases": len(
                {
                    r.get("base_run_ref", r["run_ref"])
                    for r in rows
                    if r["status"] == "execution_completed"
                }
            ),
            "states": dict(Counter(r["status"] for r in rows)),
            "evaluation_errors": sum(
                r.get("evaluation_status") == "evaluation_error" for r in rows
            ),
            "error_codes": dict(Counter(r["error_code"] for r in rows if r.get("error_code"))),
            "completed_business_turns": sum(len(r.get("business_turns", [])) for r in rows),
            "progress_age_seconds": round(
                time.time() - (directory / "manifest.json").stat().st_mtime, 1
            ),
            "interval_seconds": manifest["config"]["reporting"]["health_interval_seconds"],
            "submissions_by_observer": 0,
        }
        proc = Path("/proc") / str(job["pid"]) / "status"
        if job["process_verified"] and proc.exists():
            snapshot["worker_memory"] = {
                line.split(":", 1)[0]: line.split(":", 1)[1].strip()
                for line in proc.read_text().splitlines()
                if line.startswith(("VmRSS:", "VmHWM:", "Threads:"))
            }
        write_json(directory / "watchdog.json", snapshot)
        with (directory / "watchdog.jsonl").open("a") as log:
            log.write(json.dumps(snapshot, ensure_ascii=False) + "\n")
        print(json.dumps(snapshot, ensure_ascii=False), flush=True)
        if args.once or job["status"] != "running" or not job["process_verified"]:
            break
        time.sleep(snapshot["interval_seconds"])


if __name__ == "__main__":
    main()
