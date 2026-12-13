import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.config import Settings
from backend.app.main import create_app
from backend.app.runtime import Runtime
from backend.app.sandbox_setup import build_template

ACTORS = {"ops_rep": "asha.ops", "pm": "neha.pm", "eng_lead": "priya.eng", "compliance": "anil.compliance", "admin": "admin"}


@pytest.fixture(scope="session")
def template():
    tmp = Path(tempfile.mkdtemp(prefix="opspilot-test-template-"))
    path = build_template(tmp, Settings().python)
    yield path
    shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture()
def rt(tmp_path, template):
    return Runtime(Settings(runtime_dir=tmp_path / "runtime", llm_mode="scripted"), template_cache=template)


class Api:
    def __init__(self, client):
        self.client = client

    def __call__(self, method, path, role="ops_rep", body=None, actor=None, status=None):
        res = self.client.request(method, path, json=body, headers={"X-Actor-Role": role, "X-Actor-Id": actor or ACTORS[role]})
        if status is not None:
            assert res.status_code == status, res.text
        else:
            assert res.status_code < 400, res.text
        return res.json()


@pytest.fixture()
def api(rt):
    return Api(TestClient(create_app(rt)))
