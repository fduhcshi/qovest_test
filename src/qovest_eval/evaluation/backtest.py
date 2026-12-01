"""Independent strategy oracle and optional Linux bubblewrap execution."""

from __future__ import annotations

import csv
import json
import math
import os
import platform
import shutil
import signal
import struct
import subprocess
import tempfile
import time
from pathlib import Path

from ..models import write_json
from .rules import backtest_reference


def reference_positions(data: dict) -> list[float]:
    prices = data["prices"]
    if data.get("positions") is not None:
        weights = data["positions"]
    else:
        window = int(data.get("window", 3))
        weights = []
        if window < 1:
            raise ValueError("invalid_window")
        for i in range(len(prices) - 1):
            if i < window - 1:
                weights.append(0.0)
                continue
            average = sum(prices[i - window + 1 : i + 1]) / window
            weights.append(
                float(
                    prices[i] > average if data.get("strategy") == "trend" else prices[i] < average
                )
            )
    if len(prices) != len(weights) + 1 or len(prices) > 100000:
        raise ValueError("invalid_intervals")
    if any(not math.isfinite(float(x)) for x in prices + weights):
        raise ValueError("nonfinite_input")
    return weights


def reference(data: dict) -> dict:
    weights = reference_positions(data)
    values = backtest_reference(data["prices"], weights, data.get("cost", 0))
    equity = [1.0]
    for r in values["net_interval_returns"]:
        equity.append(equity[-1] * (1 + r))
    peak = 1.0
    drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    return dict(values, positions=weights, equity=equity, max_drawdown=drawdown)


def compare_output(actual: dict, expected: dict) -> dict:
    checks = []
    for key in (
        "gross_total_return",
        "net_total_return",
        "total_absolute_turnover",
        "positions",
        "net_interval_returns",
    ):
        value = actual.get(key)
        target = expected[key]
        try:
            if isinstance(target, list):
                good = (
                    isinstance(value, list)
                    and len(value) == len(target)
                    and all(
                        math.isclose(float(x), float(y), abs_tol=1e-7, rel_tol=1e-6)
                        for x, y in zip(value, target)
                    )
                )
            else:
                good = (
                    not isinstance(value, bool)
                    and math.isfinite(float(value))
                    and math.isclose(float(value), float(target), abs_tol=1e-7, rel_tol=1e-6)
                )
        except (TypeError, ValueError, OverflowError):
            good = False
        checks.append({"field": key, "passed": good, "expected": target, "actual": value})
    return {"passed": all(c["passed"] for c in checks), "checks": checks}


class SandboxRunner:
    """Deny network and host home; fixed mounts, no credentials, no shell interpolation."""

    def __init__(self, config: dict):
        self.config = config

    def capability(self) -> dict:
        return {
            "available": platform.system() == "Linux"
            and platform.machine() == "x86_64"
            and bool(shutil.which("bwrap"))
            and bool(shutil.which("prlimit")),
            "engine": "bubblewrap+prlimit",
            "network": "unshared",
            "credentials_mounted": False,
        }

    def run(self, code: Path, data: dict, directory: Path) -> dict:
        cap = self.capability()
        if not cap["available"]:
            return {
                "status": "unavailable",
                "reason": "bubblewrap_or_prlimit_missing",
                "capability": cap,
            }
        directory.mkdir(parents=True, exist_ok=True)
        code = code.resolve(strict=True)
        input_path = (directory / "input.json").resolve()
        write_json(input_path, data)
        stdout_path = directory / "stdout.txt"
        stderr_path = directory / "stderr.txt"
        command = [
            "prlimit",
            f"--cpu={self.config['sandbox_timeout_seconds']}",
            f"--as={self.config['sandbox_memory_mib'] * 1024**2}",
            f"--fsize={self.config['sandbox_output_mib'] * 1024**2}",
            "--nofile=64",
            "--",
            "bwrap",
            "--unshare-all",
            "--die-with-parent",
            "--new-session",
            "--clearenv",
            "--cap-drop",
            "ALL",
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind",
            "/lib",
            "/lib",
        ]
        if Path("/lib64").exists():
            command += ["--ro-bind", "/lib64", "/lib64"]
        command += [
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--dir",
            "/work",
            "--ro-bind",
            str(input_path),
            "/work/input.json",
            "--ro-bind",
            str(code),
            "/work/strategy.py",
            "--chdir",
            "/work",
            "--setenv",
            "PATH",
            "/usr/bin:/bin",
            "--setenv",
            "LANG",
            "C.UTF-8",
        ]
        # x86-64 classic BPF: deny process creation and privileged introspection.
        # Architecture and x32 syscall checks prevent alternate ABI bypasses.
        instructions = [
            (0x20, 0, 0, 4),
            (0x15, 1, 0, 0xC000003E),
            (0x06, 0, 0, 0x80000000),
            (0x20, 0, 0, 0),
            (0x45, 0, 1, 0x40000000),
            (0x06, 0, 0, 0x80000000),
        ]
        for syscall in (56, 57, 58, 435, 101, 165, 166, 272, 308, 310, 311, 321, 250, 298):
            instructions.extend([(0x15, 0, 1, syscall), (0x06, 0, 0, 0x00050001)])
        instructions.append((0x06, 0, 0, 0x7FFF0000))
        policy = tempfile.TemporaryFile()
        policy.write(b"".join(struct.pack("HBBI", *i) for i in instructions))
        policy.seek(0)
        command += [
            "--seccomp",
            str(policy.fileno()),
            "--",
            "/usr/bin/python3",
            "-I",
            "-B",
            "/work/strategy.py",
            "--input",
            "/work/input.json",
        ]
        started = time.monotonic()
        with stdout_path.open("wb") as out, stderr_path.open("wb") as err:
            process = subprocess.Popen(
                command,
                stdout=out,
                stderr=err,
                stdin=subprocess.DEVNULL,
                start_new_session=True,
                env={"PATH": os.defpath, "LANG": "C.UTF-8"},
                pass_fds=(policy.fileno(),),
            )
            policy.close()
            try:
                code_return = process.wait(timeout=self.config["sandbox_timeout_seconds"] + 5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                return {
                    "status": "timeout",
                    "duration_seconds": time.monotonic() - started,
                    "capability": cap,
                }
        result = {
            "status": "executed" if code_return == 0 else "execution_failed",
            "return_code": code_return,
            "duration_seconds": time.monotonic() - started,
            "capability": cap,
            "stdout_bytes": stdout_path.stat().st_size,
        }
        if code_return == 0:
            try:
                output = stdout_path.read_text()
                parsed = json.loads(
                    output,
                    parse_constant=lambda _: (_ for _ in ()).throw(ValueError("nonfinite_json")),
                )
                if not isinstance(parsed, dict):
                    raise ValueError("object_expected")
                result["output"] = parsed
            except (ValueError, UnicodeError):
                result.update(status="invalid_output", reason="stdout_must_be_one_json_object")
        write_json(directory / "execution.json", result)
        return result


def evaluate_generated_code(case, artifact_dir: Path, config: dict, output: Path) -> dict:
    manifest_path = artifact_dir / "manifest.json"
    artifacts = (
        json.loads(manifest_path.read_text()).get("artifacts", []) if manifest_path.exists() else []
    )
    files = [
        artifact_dir / a["local_file"]
        for a in artifacts
        if a.get("status") == "retrieved" and a.get("local_file")
    ]
    candidates = [p for p in files if p.suffix == ".py"]
    data = case.evaluation_contract.get("backtest_input")
    if not data:
        for p in files:
            if p.suffix != ".json":
                continue
            try:
                candidate = json.loads(p.read_text())
                if (
                    isinstance(candidate, dict)
                    and isinstance(candidate.get("prices"), list)
                    and candidate.get("positions") is not None
                ):
                    data = candidate
                    break
            except (OSError, ValueError):
                pass
    if not candidates or not data:
        result = {
            "status": "insufficient_delivery",
            "code_received": bool(candidates),
            "data_received": bool(data),
            "passed": False,
        }
        write_json(output / "independent-backtest.json", result)
        return result
    expected = reference(data)
    write_json(output / "independent-oracle.json", expected)
    nav_checks = []
    for p in files:
        if p.suffix != ".csv":
            continue
        try:
            rows = list(csv.DictReader(p.read_text().splitlines()))
            key = next(
                (k for k in ("equity", "nav", "net_value", "净值") if rows and k in rows[0]), None
            )
            if key is None:
                nav_checks.append({"file": p.name, "status": "unsupported_columns", "passed": None})
                continue
            values = [float(r[key]) for r in rows]
            oracle = expected["equity"]
            if len(values) == len(oracle) - 1:
                oracle = oracle[1:]
            good = len(values) == len(oracle) and all(
                math.isfinite(a) and math.isclose(a, b, abs_tol=1e-6, rel_tol=1e-6)
                for a, b in zip(values, oracle)
            )
            nav_checks.append(
                {
                    "file": p.name,
                    "status": "scored",
                    "passed": good,
                    "rows": len(values),
                    "column": key,
                }
            )
        except (OSError, ValueError, UnicodeError):
            nav_checks.append({"file": p.name, "status": "invalid_csv", "passed": False})
    write_json(
        output / "nav-csv-validation.json",
        {
            "checks": nav_checks,
            "missing": not nav_checks,
            "scope": "recognized_equity_column_against_interval_oracle",
        },
    )
    if not config["local_execution_enabled"]:
        result = {
            "status": "disabled",
            "reason": "explicit_sandbox_switch_off",
            "oracle_computed": True,
        }
        write_json(output / "independent-backtest.json", result)
        return result
    runner = SandboxRunner(config)
    base = runner.run(candidates[0], data, output / "sandbox/base")
    result = {
        "status": base["status"],
        "base": base,
        "oracle_computed": True,
        "model_code": "retrieved_untrusted_code",
        "checks": [],
        "nav_csv": nav_checks,
    }
    if base["status"] == "executed":
        result.update(compare_output(base["output"], expected))
        result["status"] = "verified" if result["passed"] else "mismatch"
        for transform in case.evaluation_contract.get("metamorphic", []):
            variant = dict(data)
            if transform == "price_scale":
                variant["prices"] = [float(x) * 10 for x in data["prices"]]
            elif transform == "higher_cost":
                variant["cost"] = float(data.get("cost", 0)) + 0.01
            elif transform == "future_mutation":
                variant["prices"] = list(data["prices"])
                variant["prices"][-1] *= 3
            else:
                continue
            execution = runner.run(candidates[0], variant, output / "sandbox" / transform)
            passed = False
            if execution["status"] == "executed":
                alternative = execution["output"]
                if transform == "future_mutation":
                    passed = alternative.get("positions", []) == base["output"].get("positions", [])
                else:
                    passed = compare_output(alternative, reference(variant))["passed"]
            result.setdefault("metamorphic_checks", []).append(
                {"transform": transform, "passed": passed, "execution_status": execution["status"]}
            )
    write_json(output / "independent-backtest.json", result)
    return result
