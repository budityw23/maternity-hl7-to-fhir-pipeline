import sys
from pathlib import Path

import pytest

FASTAPI_ROOT = Path(__file__).resolve().parents[1] / "fastapi"
sys.path.insert(0, str(FASTAPI_ROOT))


@pytest.fixture(autouse=True)
def temporary_deadletter_dir(tmp_path_factory, monkeypatch):
    """Keep test payloads out of the real dead-letter folder."""
    monkeypatch.setenv("DEADLETTER_DIR", str(tmp_path_factory.mktemp("deadletter")))
