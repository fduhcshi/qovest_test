"""Conservative local scan of intended public files; prints locations, never values."""

import json
import re
import subprocess

from qovest_eval.settings import ROOT


def audit() -> dict:
    roots = [
        ROOT / n
        for n in ("src/qovest_eval", "configs", "scripts", "tests", "examples", "docs", "reports")
    ]
    files = [
        p
        for folder in roots
        for p in folder.rglob("*")
        if p.is_file()
        and "__pycache__" not in p.parts
        and "private" not in p.relative_to(ROOT).parts
    ]
    files += [
        ROOT / n
        for n in ("README.md", "pyproject.toml", "main.py", "uv.lock", ".gitignore", ".env.example")
        if (ROOT / n).exists()
    ]
    findings = []
    patterns = {
        "credential_token": r"eyJ[A-Za-z0-9_-]{24,}\.[A-Za-z0-9_-]{20,}",
        "real_session_assignment": r"maas_fin_session=[^\s;\"']{20,}",
        "personal_absolute_path": r"/Users/[^/\s]+/",
    }
    for p in files:
        try:
            text = p.read_text(encoding="utf-8")
        except (ValueError, OSError):
            continue
        for name, pattern in patterns.items():
            # The scanner's regex source is not a finding.
            if p.name == "audit_public.py":
                continue
            if re.search(pattern, text):
                findings.append({"path": str(p.relative_to(ROOT)), "type": name})
    git = {"repository": False, "tracked_private_files": [], "history_scanned": False}
    try:
        result = subprocess.run(
            ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=False
        )
        if result.returncode == 0:
            git["repository"] = True
            git["tracked_private_files"] = [
                s
                for s in result.stdout.splitlines()
                if s.startswith((".private/", "outputs/", ".env")) and s != ".env.example"
            ]
    except OSError:
        pass
    return {
        "candidate_files_scanned": len(files),
        "findings": findings,
        "git": git,
        "scope": "intended_public_current_files_only_not_full_secret_detection_or_history_audit",
        "status": "passed" if not findings and not git["tracked_private_files"] else "needs_review",
    }


if __name__ == "__main__":
    result = audit()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    raise SystemExit(0 if result["status"] == "passed" else 2)
