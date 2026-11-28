import os

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "t.db"))
    monkeypatch.setenv("WORKSPACE_DIR", str(tmp_path / "ws"))
    monkeypatch.setenv("LLM_PROVIDER", "mock")
    monkeypatch.setenv("RUN_SYNC", "true")
    monkeypatch.setenv("AUTO_EXPLORE", "true")
    monkeypatch.delenv("ACCESS_PASSWORD", raising=False)
    os.makedirs(tmp_path / "ws", exist_ok=True)
    from app.tools import registry

    # no network in tests: replace read-only tools with fakes
    fake = {
        "web_search": lambda a: {"summary": "1 نتيجة", "results": [{"title": "t", "url": "https://example.com", "snippet": "s"}], "source": "https://ddg.test"},
        "read_page": lambda a: {"summary": "Example", "text": "نص تجريبي", "source": a["url"]},
        "geo_lookup": lambda a: {"summary": "الرياض", "found": True, "lat": 24.7, "lon": 46.7, "source": "https://osm.test"},
    }
    for name, fn in fake.items():
        monkeypatch.setattr(registry.REGISTRY[name], "func", fn)
    from app.main import app
    return TestClient(app)
