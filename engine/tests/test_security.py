from burrow_engine.api.security import host_allowed


def test_health_is_open(client):
    r = client.get("/health", headers={"Authorization": ""})
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_token_required(client):
    assert client.get("/v1/settings", headers={"Authorization": ""}).status_code == 401
    assert client.get("/v1/settings", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/v1/settings").status_code == 200


def test_foreign_host_refused(client):
    r = client.get("/health", headers={"Host": "evil.example"})
    assert r.status_code == 421


def test_preflight_from_tauri_origin(client):
    r = client.options(
        "/v1/settings",
        headers={
            "Origin": "tauri://localhost",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert r.status_code == 200
    assert r.headers["access-control-allow-origin"] == "tauri://localhost"


def test_host_allowed():
    assert host_allowed("127.0.0.1:5000")
    assert host_allowed("localhost")
    assert host_allowed("[::1]:80")
    assert not host_allowed("127.0.0.1.evil.example")
    assert not host_allowed(None)
