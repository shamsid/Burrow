import uuid

from burrow_engine import catalogue
from burrow_engine.hardware import fit_label
from burrow_engine.ids import uuid7


def test_collections_crud(client):
    assert client.get("/v1/collections").json() == {"collections": []}
    r = client.post("/v1/collections", json={"name": "Lease agreements"})
    assert r.status_code == 201
    created = r.json()
    assert created["name"] == "Lease agreements" and created["file_count"] == 0
    assert client.post("/v1/collections", json={"name": "Lease agreements"}).status_code == 409
    assert client.post("/v1/collections", json={"name": "   "}).status_code == 422
    assert len(client.get("/v1/collections").json()["collections"]) == 1
    assert client.delete(f"/v1/collections/{created['id']}").status_code == 204
    assert client.delete(f"/v1/collections/{created['id']}").status_code == 404


def test_settings_defaults_and_updates(client):
    s = client.get("/v1/settings").json()["settings"]
    assert s["offline_mode"] is True and s["share_usage_data"] is False
    assert client.put("/v1/settings/theme", json={"value": "dark"}).status_code == 200
    assert client.get("/v1/settings").json()["settings"]["theme"] == "dark"
    assert client.put("/v1/settings/theme", json={"value": "pink"}).status_code == 422
    assert client.put("/v1/settings/offline_mode", json={"value": "no"}).status_code == 422
    assert client.put("/v1/settings/nope", json={"value": 1}).status_code == 404


def test_system_and_models(client):
    system = client.get("/v1/system").json()
    assert system["hardware"]["memory_mb"] > 0
    models = client.get("/v1/models").json()["models"]
    assert {m["role"] for m in models} >= {"chat", "embedding", "reranker"}


def test_fit_labels():
    assert fit_label(4000, 16384) == "runs_well"
    assert fit_label(12000, 16384) == "runs_slowly"
    assert fit_label(20000, 16384) == "too_large"
    assert fit_label(None, 16384) is None


def test_recommended_model_follows_memory():
    assert catalogue.recommended_chat_model(16 * 1024) == "qwen3.5-9b"
    assert catalogue.recommended_chat_model(8 * 1024) == "qwen3.5-4b"
    assert catalogue.recommended_chat_model(2 * 1024) is None


def test_uuid7_floor_sorts_below_ids_made_after_it():
    from burrow_engine.ids import uuid7, uuid7_floor

    for _ in range(200):
        floor = uuid7_floor()
        assert uuid7() >= floor
    assert uuid.UUID(uuid7_floor()).version == 7


def test_uuid7_is_sortable_and_versioned():
    a, b = uuid7(), uuid7()
    assert a[14] == "7"
    assert a[:13] <= b[:13]
