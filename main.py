"""Thin entry point. Install the project before running: pip install -e '.[dev]'."""

from qovest_eval.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
