"""Recompute a frozen 27-case cohort without platform or judge access."""

import argparse
import json
from pathlib import Path

from qovest_eval.evaluation.stage27 import FrozenStudy


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--snapshot", default="data/frozen/outputs/research40-20261111-232355")
    p.add_argument("--output", default="outputs/stage27")
    a = p.parse_args()
    print(
        json.dumps(
            FrozenStudy(Path(a.snapshot), Path(a.output)).run(), ensure_ascii=False, indent=2
        )
    )


if __name__ == "__main__":
    main()
