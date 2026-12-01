import json

from qovest_eval.collection.artifacts import ArtifactCollector
from qovest_eval.integrations.fixture import fixture_factory
from qovest_eval.repository import Repository
from qovest_eval.runner.coordinator import RunCoordinator
from qovest_eval.settings import ROOT


def test_parallel_repeats_have_unique_files(settings, cases):
    settings.config["run"].update(repetitions=3, max_active_jobs="all")
    c = RunCoordinator(settings, None, fixture=True)
    c.factory = fixture_factory(settings, c.redactor, ROOT / "examples/traces/fixtures.json")
    directory = c.execute(cases[:1], experiment_id="isolated-files")
    records = Repository(directory).runs()
    assert len({r["artifact_namespace"] for r in records}) == 3
    for r in records:
        assert r["status"] == "execution_completed" and r["artifact_status"] == "retrieved"
        manifest = json.loads(
            (directory / "cases" / r["run_ref"] / "artifacts/manifest.json").read_text()
        )
        assert manifest["artifacts"][0]["path"].startswith(r["artifact_namespace"])


def test_cross_run_file_is_not_read_back(tmp_path):
    submissions = []
    result = ArtifactCollector().collect(
        '<workspace-file path="eval-runs/other/report.md"/>',
        tmp_path,
        lambda p, i: submissions.append(p),
        3,
        expected_namespace="eval-runs/current/",
    )
    assert not submissions
    assert result["artifacts"][0]["reason"] == "namespace_mismatch"
