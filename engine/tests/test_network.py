"""What can leave this computer: offline mode, notices and the log (M1-18, M1-19)."""

from __future__ import annotations

import pytest
from sqlalchemy import text

from burrow_engine import catalogue
from burrow_engine.network import HostNotAllowed, NetworkGate, NoticeNeeded, OfflineModeOn

HF = "https://huggingface.co/org/model/resolve/main/model.gguf"


def gate_for(app) -> NetworkGate:
    return app.state.gate


def recent(client):
    return client.get("/v1/network").json()["recent"]


def test_defaults(client):
    info = client.get("/v1/network").json()
    assert info["offline_mode"] is True
    [purpose] = info["purposes"]
    assert purpose["id"] == "model_download"
    assert purpose["destination"] == "Hugging Face"
    assert purpose["hosts"] == ["huggingface.co", "hf.co"]
    assert "Never your files" in purpose["sends"]
    assert purpose["allowed_since"] is None
    assert info["recent"] == []


def test_gate_needs_offline_off_and_the_notice(client):
    gate = gate_for(client.app)
    with pytest.raises(OfflineModeOn):
        gate.check("model_download", HF)
    client.put("/v1/settings/offline_mode", json={"value": False})
    with pytest.raises(NoticeNeeded):
        gate.check("model_download", HF)

    assert client.post("/v1/network/consents/model_download").status_code == 204
    assert client.post("/v1/network/consents/model_download").status_code == 204  # once is kept
    gate.check("model_download", HF)
    with pytest.raises(HostNotAllowed):  # consent never widens the hosts
        gate.check("model_download", "https://example.com/model.gguf")
    # This computer's own addresses never leave it, so they aren't logged.
    gate.check("model_download", "http://127.0.0.1:9/x")

    log = recent(client)
    assert [(r["host"], r["allowed"]) for r in log] == [
        ("example.com", False),
        ("huggingface.co", True),
        ("huggingface.co", False),
        ("huggingface.co", False),
    ]
    info = client.get("/v1/network").json()
    assert info["purposes"][0]["allowed_since"] is not None

    assert client.delete("/v1/network/consents/model_download").status_code == 204
    assert client.get("/v1/network").json()["purposes"][0]["allowed_since"] is None
    with pytest.raises(NoticeNeeded):
        gate.check("model_download", HF)

    assert client.post("/v1/network/consents/telemetry").status_code == 404
    assert client.delete("/v1/network/consents/telemetry").status_code == 404


def test_download_shows_the_notice_first(client, monkeypatch):
    monkeypatch.setattr(catalogue, "HF_BASE", "https://huggingface.co")
    client.put("/v1/settings/offline_mode", json={"value": False})
    model_id = client.get("/v1/models").json()["models"][0]["id"]
    r = client.post(f"/v1/models/{model_id}/download", json={"confirm_too_large": True})
    assert r.status_code == 409
    detail = r.json()["detail"]
    assert detail["code"] == "notice_needed"
    assert detail["destination"] == "Hugging Face"
    assert detail["hosts"] == ["huggingface.co", "hf.co"]
    assert "Never your files" in detail["sends"]
    # Nothing was queued, and nothing tried to leave.
    with client.app.state.db.connect() as conn:
        assert conn.execute(text("SELECT COUNT(*) FROM jobs")).scalar() == 0
    assert recent(client) == []
