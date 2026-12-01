"""Paired comparisons resampled by base case, never by individual claims."""

import random
from collections import defaultdict


def paired_bootstrap(
    rows: list[dict], left: str, right: str, *, metric="numeric_accuracy", seed=42, iterations=2000
) -> dict:
    grouped = defaultdict(lambda: defaultdict(list))
    for row in rows:
        value = row.get(metric)
        if value is not None and row["mode"] in {left, right}:
            grouped[row["case_id"]][row["mode"]].append(float(value))
    differences = []
    for modes in grouped.values():
        if modes[left] and modes[right]:
            differences.append(
                sum(modes[right]) / len(modes[right]) - sum(modes[left]) / len(modes[left])
            )
    n = len(differences)
    result = {
        "metric": metric,
        "left": left,
        "right": right,
        "paired_base_cases": n,
        "direction": "right_minus_left",
        "cluster": "case_id",
        "seed": seed,
    }
    if not differences:
        return dict(result, status="unavailable", mean_difference=None, ci95=None)
    mean = sum(differences) / n
    if n < 2:
        return dict(result, status="insufficient_clusters", mean_difference=mean, ci95=None)
    rng = random.Random(seed)
    samples = sorted(sum(rng.choices(differences, k=n)) / n for _ in range(iterations))
    return dict(
        result,
        status="exploratory",
        mean_difference=mean,
        ci95=[samples[int(0.025 * (iterations - 1))], samples[int(0.975 * (iterations - 1))]],
        iterations=iterations,
        limitation="Case clusters only; issuer/event overlaps require a coarser dataset cluster before confirmatory use. No multiple-testing significance claim.",
    )
