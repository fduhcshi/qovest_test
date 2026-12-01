import json
import threading

import pytest
import yaml

from qovest_eval.cli import main
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.settings import load_settings, parse_concurrency


def run_scheduler(settings, cases, experiment, barrier_size):
    coordinator = RunCoordinator(settings, None, fixture=True)
    barrier = threading.Barrier(barrier_size, timeout=5)
    lock = threading.Lock()
    active = peak = 0
    starts = []

    def worker(ref):
        nonlocal active, peak
        record = coordinator.repo.get(ref)
        with lock:
            active += 1
            peak = max(peak, active)
            starts.append((record["case_id"], record["request_mode"], record["repeat"]))
        try:
            barrier.wait()
            record["status"] = "execution_completed"
            coordinator.repo.put(record)
        finally:
            with lock:
                active -= 1

    coordinator._case = worker
    directory = coordinator.execute(
        cases,
        experiment_id=experiment,
        modes=["light", "standard", "deep"] if barrier_size == 9 else None,
    )
    return directory, peak, starts


def test_all_modes_and_repetitions_can_run_concurrently(settings, cases):
    settings.config["run"].update(repetitions=3, max_active_jobs="all")
    directory, peak, starts = run_scheduler(settings, cases[:1], "all-nine", 9)
    assert peak == 9
    assert len(set(starts)) == 9
    assert all(r["status"] == "execution_completed" for r in Repository(directory).runs())


def test_integer_limit_caps_active_runs(settings, cases):
    settings.config["run"].update(repetitions=3, max_active_jobs=2)
    directory, peak, starts = run_scheduler(settings, cases[:2], "limited-two", 2)
    assert peak == 2 and len(starts) == 6
    assert all(r["status"] == "execution_completed" for r in Repository(directory).runs())


@pytest.mark.parametrize("value", [0, -1, False, 1.5, "unlimited", "10"])
def test_bad_yaml_concurrency_rejected(value):
    with pytest.raises(ValueError):
        load_settings(overrides={"run": {"max_active_jobs": value}})


def test_cli_concurrency_and_default_plan(settings, cases):
    assert parse_concurrency("all") == "all"
    assert parse_concurrency("10") == 10
    s = load_settings("configs/profiles/large.yaml")
    from qovest_eval.datasets.research40 import generate_research40

    generated = generate_research40("2026-11-10T00:00:00+08:00")
    p = RunCoordinator(s, None).plan(generated)
    assert p["base_cases"] == p["runs"] == 40 and p["effective_workers"] == 10
    assert p["business_messages"] == 76 and p["business_budget_sufficient"]
    assert p["max_attempts"] == 3


def test_resume_accepts_and_persists_reduced_concurrency(settings, cases, tmp_path):
    settings.config["run"].update(repetitions=3, max_active_jobs="all")
    directory, _, _ = run_scheduler(settings, cases[:1], "reduce-on-resume", 3)
    config = tmp_path / "resume.yaml"
    config.write_text(yaml.safe_dump({"run": {"output_dir": settings.config["run"]["output_dir"]}}))
    assert (
        main(
            [
                "resume",
                "--experiment-id",
                directory.name,
                "--config",
                str(config),
                "--max-active-jobs",
                "2",
            ]
        )
        == 0
    )
    manifest = json.loads((directory / "manifest.json").read_text())
    assert manifest["config"]["run"]["max_active_jobs"] == 2
    assert manifest["initial_config"]["run"]["max_active_jobs"] == "all"


def test_recoveries_are_parallel_and_precede_new_runs(settings, cases):
    settings.config["run"]["max_active_jobs"] = "all"
    directory, _, _ = run_scheduler(settings, cases[:4], "recover-before-fresh", 4)
    repo = Repository(directory)
    for i, r in enumerate(repo.runs()):
        r["status"] = "submit_unknown" if i < 2 else "planned"
        repo.put(r)
    resumed = RunCoordinator(settings, None, fixture=True)
    barrier = threading.Barrier(2, timeout=5)
    fresh_checks = []

    def worker(ref):
        record = resumed.repo.get(ref)
        if record["status"] == "submit_unknown":
            barrier.wait()
        else:
            fresh_checks.append(
                all(
                    resumed.repo.get(f"run-{i:05}")["status"] == "execution_completed"
                    for i in (1, 2)
                )
            )
        record["status"] = "execution_completed"
        resumed.repo.put(record)

    resumed._case = worker
    resumed.execute([], experiment_id=directory.name, resume=True)
    assert fresh_checks == [True, True]
