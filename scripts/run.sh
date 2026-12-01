#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
if [[ -n "${QOVEST_PYTHON:-}" ]]; then
  PY="$QOVEST_PYTHON"
elif [[ -n "${CONDA_PREFIX:-}" && -x "$CONDA_PREFIX/bin/python" ]]; then
  PY="$CONDA_PREFIX/bin/python"
elif [[ -n "${VIRTUAL_ENV:-}" && -x "$VIRTUAL_ENV/bin/python" ]]; then
  PY="$VIRTUAL_ENV/bin/python"
elif [[ -x "$ROOT/.venv/bin/python" ]]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="$(command -v python3)"
fi
"$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3,10) else "需要 Python >=3.10")'
BACKGROUND=0
ARGS=()
for arg in "$@"; do
  if [[ "$arg" == "--background" ]]; then BACKGROUND=1; else ARGS+=("$arg"); fi
done
if [[ "$BACKGROUND" == 1 ]]; then
  exec "$PY" -u -m qovest_eval.launcher launch -- "${ARGS[@]}"
else
  exec "$PY" -u "$ROOT/main.py" "${ARGS[@]}"
fi
