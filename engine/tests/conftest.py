import pytest
from fastapi.testclient import TestClient

from burrow_engine.app import create_app
from burrow_engine.config import Settings

TOKEN = "test-token"


@pytest.fixture
def settings(tmp_path):
    return Settings(data_dir=tmp_path / "data", token=TOKEN)


@pytest.fixture
def client(settings):
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        yield c
