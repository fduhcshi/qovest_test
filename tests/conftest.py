from copy import deepcopy
from dataclasses import replace

import pytest

from qovest_eval.settings import ROOT, Secrets, load_settings


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for key in ("API_BASE_URL", "API_COOKIE", "AUTH_COOKIE_FILE", "API_WORKSPACE_ID"):
        monkeypatch.delenv(key, raising=False)
    config = deepcopy(load_settings().config)
    config["run"]["output_dir"] = str(tmp_path / "outputs")
    config["run"]["max_cases"] = 5
    config["run"]["repetitions"] = 1
    config["run"]["max_attempts"] = 1
    config["session"]["wait_for_credentials"] = False
    config["reporting"]["build_site"] = False
    return replace(
        load_settings(),
        config=config,
        secrets=Secrets("https://fixture.invalid", "fake_session=not-a-real-secret", None, ""),
    )


@pytest.fixture
def cases():
    from qovest_eval.datasets.loaders import load_cases

    return load_cases(ROOT / "examples/cases.jsonl")
