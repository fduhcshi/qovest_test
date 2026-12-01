"""Durable server-side heartbeat; it needs no open chat or external scheduler."""

import os
import resource
from collections import Counter
from pathlib import Path

from ..models import REMOTE_UNRESOLVED, utcnow


def health_snapshot(rows, manifest):
    bases = {}
    for row in rows:
        base = row.get("base_run_ref", row["run_ref"])
        bases.setdefault(base, []).append(row)
    result = {
        "at": utcnow(),
        "pid": os.getpid(),
        "experiment_status": manifest["status"],
        "base_cases": len(bases),
        "attempts": len(rows),
        "successful_cases": sum(
            any(r["status"] == "execution_completed" for r in attempts)
            for attempts in bases.values()
        ),
        "states": dict(Counter(r["status"] for r in rows)),
        "remote_unknown": sum(r["status"] in REMOTE_UNRESOLVED for r in rows),
        "evaluation_errors": sum(r.get("evaluation_status") == "evaluation_error" for r in rows),
        "reserved_messages": manifest.get("reserved_messages"),
        "cpu_seconds": resource.getrusage(resource.RUSAGE_SELF).ru_utime
        + resource.getrusage(resource.RUSAGE_SELF).ru_stime,
        "peak_rss_native_units": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
        "rss_units": "KiB on Linux, bytes on macOS",
        "cookie_values_logged": False,
    }
    if Path("/proc/self/fd").exists():
        result["open_file_descriptors"] = len(list(Path("/proc/self/fd").iterdir()))
    return result
