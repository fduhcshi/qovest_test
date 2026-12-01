import hashlib
import json
import platform
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path


def environment_record(root: Path, cases: list[dict]) -> dict:
    files = sorted(
        p
        for folder in ("src", "configs", "scripts", "tests", "examples")
        for p in (root / folder).rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and p.suffix not in {".pyc"}
    )
    hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    packages = {}
    for name in ("httpx", "PyYAML", "Markdown", "qovest-eval"):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = "not-installed"
    git = {"commit": None, "dirty": None}
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=root, capture_output=True, text=True, check=False
        )
        if proc.returncode == 0:
            git["commit"] = proc.stdout.strip()
            status = subprocess.run(
                ["git", "status", "--porcelain"],
                cwd=root,
                capture_output=True,
                text=True,
                check=False,
            )
            git["dirty"] = bool(status.stdout.strip())
    except OSError:
        pass
    return {
        "python": platform.python_version(),
        "system": platform.system(),
        "packages": packages,
        "git": git,
        "source_sha256": hashes,
        "case_manifest_sha256": hashlib.sha256(
            json.dumps(cases, ensure_ascii=False, sort_keys=True).encode()
        ).hexdigest(),
    }
