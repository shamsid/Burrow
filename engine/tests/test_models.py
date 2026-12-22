import hashlib
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from burrow_engine import catalogue
from burrow_engine.app import create_app
from burrow_engine.models import downloads as downloads_mod
from burrow_engine.models.downloads import verify
from burrow_engine.network import HostNotAllowed, NetworkGate, OfflineModeOn, host_allowed

from .conftest import TOKEN
from .model_fakes import (
    FileServer,
    fake_catalogue,
    file_entry,
    write_fake_llama_server,
)


@pytest.fixture
def files():
    server = FileServer()
    yield server
    server.close()


@pytest.fixture
def models(files, monkeypatch, tmp_path):
    entries = fake_catalogue(files)
    monkeypatch.setattr(catalogue, "load", lambda: entries)
    monkeypatch.setattr(catalogue, "HF_BASE", files.base)
    monkeypatch.setenv("BURROW_DISABLE_MLX", "1")
    monkeypatch.setenv("BURROW_LLAMA_SERVER", str(tmp_path / "no-such-llama-server"))
    monkeypatch.setattr(downloads_mod, "MAX_WAIT_S", 1)
    return entries


@pytest.fixture
def app_client(settings, models):
    # No embedder given, so the embedding server feeds the import queue.
    app = create_app(settings, embedder=None)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        c.put("/v1/settings/offline_mode", json={"value": False})
        yield c


def model(client, model_id):
    return next(m for m in client.get("/v1/models").json()["models"] if m["id"] == model_id)


def wait_for(client, model_id, status, timeout=30):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        m = model(client, model_id)
        if m["status"] == status:
            return m
        time.sleep(0.05)
    raise AssertionError(f"{model_id} stayed {model(client, model_id)['status']}, wanted {status}")


def test_catalogue_has_real_files_and_hashes():
    for m in catalogue.load():
        for fmt, spec in m["formats"].items():
            assert spec["repo"] and spec["files"], (m["id"], fmt)
            for f in spec["files"]:
                assert f["size"] > 0 and (
                    len(f.get("sha256", "")) == 64 or len(f.get("git_sha1", "")) == 40
                )
    chat = {m["id"]: m for m in catalogue.graded(16 * 1024) if m["role"] == "chat"}
    assert chat["qwen3.5-4b"]["size_bytes"] == 2740937888
    assert catalogue.recommended_chat_model(8 * 1024) == "qwen3.5-4b"
    url = catalogue.files_for(catalogue.get("qwen3-embedding-0.6b"), "gguf")[0]["url"]
    assert url.startswith("https://huggingface.co/Qwen/Qwen3-Embedding-0.6B-GGUF/resolve/")


def test_mlx_format_only_for_chat_on_apple_silicon():
    chat = catalogue.get("qwen3.5-9b")
    assert catalogue.format_for(chat, mlx_available=True) == "mlx"
    assert catalogue.format_for(chat, mlx_available=False) == "gguf"
    assert catalogue.format_for(catalogue.get("qwen3-embedding-0.6b"), True) == "gguf"


def test_verify_sha256_and_git_blob(tmp_path):
    data = b"hello burrow"
    path = tmp_path / "f"
    path.write_bytes(data)
    assert verify(path, file_entry("f", data))
    assert verify(path, file_entry("f", data, "git"))
    # git's blob id for "hello burrow" is the SHA-1 of the header plus content
    assert (
        file_entry("f", data, "git")["git_sha1"]
        == hashlib.sha1(b"blob 12\0hello burrow").hexdigest()
    )
    assert not verify(path, {"name": "f", "size": len(data), "sha256": "0" * 64})


def test_network_gate_rules():
    assert host_allowed("model_download", "https://huggingface.co/x/resolve/main/a.gguf")
    assert host_allowed("model_download", "https://cas-bridge.xethub.hf.co/abc")
    assert not host_allowed("model_download", "http://huggingface.co/x")
    assert not host_allowed("model_download", "https://huggingface.co.evil.example/x")
    assert not host_allowed("model_download", "https://example.com/x")
    offline = NetworkGate(lambda: True)
    with pytest.raises(OfflineModeOn):
        offline.check("model_download", "https://huggingface.co/x")
    with pytest.raises(HostNotAllowed):
        NetworkGate(lambda: False).check("telemetry", "https://huggingface.co/x")


def test_redirect_to_another_host_is_blocked(files):
    files.files["/r"] = b""
    gate = NetworkGate(lambda: False)

    def redirect(request):
        return httpx.Response(302, headers={"Location": "https://example.com/stolen"})

    with gate.client("model_download", files.base + "/r", httpx.Timeout(5)) as client:
        client._transport = httpx.MockTransport(redirect)
        with pytest.raises(HostNotAllowed, match="example.com"):
            client.get(files.base + "/r")


@pytest.fixture
def no_proxies(monkeypatch):
    for name in (
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
    ):
        monkeypatch.delenv(name, raising=False)


def test_redirects_to_hugging_face_storage_are_followed(no_proxies):
    # Hugging Face answers with a relative redirect for renamed repos, then sends
    # large files to its storage host. Both are allowed; each is checked as the
    # full address it resolves to.
    seen = []
    gate = NetworkGate(
        lambda: False, consented=lambda _p: True, record=lambda p, h, a: seen.append((h, a))
    )
    start = "https://huggingface.co/old/resolve/main/a.gguf"

    def hf(request):
        if request.url.path.startswith("/old/"):
            return httpx.Response(307, headers={"Location": "/new/resolve/main/a.gguf"})
        if request.url.host == "huggingface.co":
            return httpx.Response(
                302, headers={"Location": "https://cas-bridge.xethub.hf.co/x?sig=1"}
            )
        return httpx.Response(200, content=b"model")

    with gate.client("model_download", start, httpx.Timeout(5)) as client:
        client._transport = httpx.MockTransport(hf)
        response = client.get(start)
    assert response.content == b"model"
    assert seen == [
        ("huggingface.co", True),
        ("huggingface.co", True),
        ("cas-bridge.xethub.hf.co", True),
    ]


def test_blocked_address_is_named(no_proxies):
    gate = NetworkGate(lambda: False, consented=lambda _p: True)
    start = "https://huggingface.co/a"

    def elsewhere(request):
        if request.url.host == "huggingface.co":
            return httpx.Response(302, headers={"Location": "https://evil.example/x?token=secret"})
        return httpx.Response(200)

    with gate.client("model_download", start, httpx.Timeout(5)) as client:
        client._transport = httpx.MockTransport(elsewhere)
        with pytest.raises(HostNotAllowed) as blocked:
            client.get(start)
    assert "evil.example" in str(blocked.value)
    assert "secret" not in str(blocked.value)


def test_offline_mode_blocks_downloads(settings, models):
    app = create_app(settings, embedder=None)
    with TestClient(app, base_url="http://127.0.0.1") as c:
        c.headers["Authorization"] = f"Bearer {TOKEN}"
        listing = c.get("/v1/models").json()
        assert listing["offline_mode"] is True
        r = c.post("/v1/models/tiny-chat/download")
        assert r.status_code == 409 and r.json()["detail"]["code"] == "offline_mode"


def test_download_resumes_after_lost_connection(app_client, files, settings):
    files.cut_after = 1_500_000  # the first response drops partway through the chat file
    # Only the chat model, so the cut lands on it.
    app = app_client.app
    app.state.downloads.start("tiny-chat", with_search_models=False)
    m = wait_for(app_client, "tiny-chat", "ready")
    assert m["downloaded_bytes"] == m["size_bytes"] == 3 * 1024 * 1024
    assert any(r and r != "bytes=0-" for r in files.ranges), files.ranges  # resumed with Range
    path = settings.data_dir / "models" / "tiny-chat" / "gguf" / "chat.gguf"
    assert path.read_bytes() == files.files["/t/chat/resolve/main/chat.gguf"]
    assert not list(path.parent.glob("*.part"))
    # The first chat model to finish is the one in use.
    assert app_client.get("/v1/models").json()["chat_model_id"] == "tiny-chat"
    assert model(app_client, "tiny-chat")["in_use"] is True


def test_server_that_ignores_range_starts_the_file_again(app_client, files):
    files.cut_after = 1_000_000
    files.ignore_range = True
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    wait_for(app_client, "tiny-chat", "ready")


def test_chat_download_brings_the_search_models(app_client):
    r = app_client.post("/v1/models/tiny-chat/download")
    assert r.status_code == 200
    assert set(r.json()["queued"]) == {"tiny-chat", "tiny-embed", "tiny-rerank"}
    for model_id in ("tiny-embed", "tiny-rerank", "tiny-chat"):
        wait_for(app_client, model_id, "ready")
    # Asking again queues nothing.
    assert app_client.post("/v1/models/tiny-chat/download").json()["queued"] == []


def test_checksum_mismatch_fails_with_a_reason(app_client, files, models):
    files.files["/t/chat/resolve/main/chat.gguf"] = (
        b"x" * models[0]["formats"]["gguf"]["files"][0]["size"]
    )
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    m = wait_for(app_client, "tiny-chat", "failed")
    assert "checksum" in m["error"]
    folder = app_client.app.state.settings.data_dir / "models" / "tiny-chat" / "gguf"
    assert not list(folder.iterdir())  # the bad file was deleted


def test_missing_file_fails(app_client, files):
    del files.files["/t/chat/resolve/main/chat.gguf"]
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    assert "HTTP 404" in wait_for(app_client, "tiny-chat", "failed")["error"]


def test_no_connection_waits_then_continues(app_client, files):
    files.status = 503
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    m = wait_for(app_client, "tiny-chat", "waiting")
    assert m["error"]
    files.status = None
    assert app_client.post("/v1/models/retry").status_code == 204
    wait_for(app_client, "tiny-chat", "ready")


def test_pause_and_resume(app_client, files):
    files.delay_per_chunk = 0.05
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    deadline = time.monotonic() + 10
    while model(app_client, "tiny-chat")["downloaded_bytes"] == 0 and time.monotonic() < deadline:
        time.sleep(0.05)
    assert app_client.post("/v1/models/tiny-chat/pause").status_code == 204
    m = wait_for(app_client, "tiny-chat", "paused")
    assert 0 < m["downloaded_bytes"] < m["size_bytes"]
    files.delay_per_chunk = 0
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    wait_for(app_client, "tiny-chat", "ready")
    assert any(r and r != "bytes=0-" for r in files.ranges)


def test_too_large_needs_confirming(app_client, models, monkeypatch):
    models[0]["memory_needed_mb"] = 10**9
    r = app_client.post("/v1/models/tiny-chat/download")
    assert r.status_code == 409 and r.json()["detail"]["code"] == "too_large"
    r = app_client.post("/v1/models/tiny-chat/download", json={"confirm_too_large": True})
    assert r.status_code == 200
    wait_for(app_client, "tiny-chat", "ready")
    app_client.put("/v1/settings/chat_model_id", json={"value": None})
    assert app_client.post("/v1/models/tiny-chat/use").status_code == 409
    assert app_client.post("/v1/models/tiny-chat/use", json={"confirm_too_large": True}).json() == {
        "chat_model_id": "tiny-chat"
    }


def test_remove_and_built_in_models_stay(app_client, settings):
    app_client.app.state.downloads.start("tiny-chat", with_search_models=False)
    wait_for(app_client, "tiny-chat", "ready")
    assert app_client.delete("/v1/models/tiny-chat").status_code == 204
    m = model(app_client, "tiny-chat")
    assert m["status"] == "available" and m["downloaded_bytes"] == 0
    assert not (settings.data_dir / "models" / "tiny-chat").exists()
    assert app_client.get("/v1/models").json()["chat_model_id"] is None
    assert app_client.delete("/v1/models/tiny-embed").status_code == 409
    assert app_client.post("/v1/models/tiny-chat/use").status_code == 409  # not downloaded


def test_servers_start_and_serve(app_client, tmp_path, monkeypatch, settings):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    monkeypatch.setenv("BURROW_LLAMA_SERVER", str(write_fake_llama_server(bin_dir)))
    state = app_client.app.state
    assert state.servers.runtime()["llama_server"] is True
    assert app_client.post("/v1/models/tiny-chat/download").status_code == 200
    for model_id in ("tiny-embed", "tiny-rerank", "tiny-chat"):
        wait_for(app_client, model_id, "ready")

    # The search servers start by themselves once their models are downloaded.
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        servers = app_client.get("/v1/models").json()["servers"]
        if servers["embedding"]["state"] == servers["reranker"]["state"] == "running":
            break
        time.sleep(0.1)
    assert servers["embedding"]["state"] == "running", servers
    assert servers["embedding"]["engine"] == "llama.cpp"

    # The import queue now has an embedder, pointed at the local server.
    embedder = state.importer.embedder
    assert embedder is not None and embedder.model_id == "tiny-embed"
    assert len(embedder.embed(["a lease agreement"])[0]) == 16

    ranked = state.servers.reranker().rerank(
        "notice period", ["rent is due monthly", "the notice period is two months"]
    )
    assert ranked[0][0] == 1

    # Chat starts on first use, with the context length and chat template flags.
    chat = state.servers.ensure("chat")
    reply = httpx.post(
        f"{chat.base_url}/v1/chat/completions",
        json={"messages": [{"role": "user", "content": "hi"}]},
        headers={"Authorization": f"Bearer {chat.api_key}"},
        trust_env=False,
    )
    assert reply.json()["choices"][0]["message"]["content"] == "ok"
    log = (settings.data_dir / "logs" / "chat-server.log").read_text()
    assert '"--jinja"' in log and '"2048"' in log

    # The chat service's view of it: streamed pieces, and token counts from the server.
    model = state.servers.chat_model()
    assert model.model_id == "tiny-chat" and model.context_length == 2048
    assert "".join(model.stream([{"role": "user", "content": "hi"}], 64)) == (
        "The notice period is two months [1]."
    )
    assert model.count_tokens("one two three") == 3

    # A crash shows on the Models screen; Restart brings it back.
    chat.proc.kill()
    deadline = time.monotonic() + 10
    while app_client.get("/v1/models").json()["servers"]["chat"]["state"] != "crashed":
        assert time.monotonic() < deadline
        time.sleep(0.1)
    assert "stopped unexpectedly" in app_client.get("/v1/models").json()["servers"]["chat"]["error"]
    assert app_client.post("/v1/models/servers/chat/restart").status_code == 202
    deadline = time.monotonic() + 30
    while app_client.get("/v1/models").json()["servers"]["chat"]["state"] != "running":
        assert time.monotonic() < deadline
        time.sleep(0.1)

    # Removing the chat model stops its server.
    assert app_client.delete("/v1/models/tiny-chat").status_code == 204
    assert app_client.get("/v1/models").json()["servers"]["chat"]["state"] == "stopped"


def test_server_missing_binary_is_reported(app_client):
    app_client.app.state.downloads.start("tiny-embed", with_search_models=False)
    wait_for(app_client, "tiny-embed", "ready")
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        embedding = app_client.get("/v1/models").json()["servers"]["embedding"]
        if embedding["state"] == "failed":
            break
        time.sleep(0.05)
    assert "isn't installed" in embedding["error"]


def test_llama_server_found_in_homebrew_on_a_mac(tmp_path, monkeypatch):
    # An app opened from Finder doesn't get the terminal's PATH, so Homebrew's
    # folder is searched by name on macOS.
    from burrow_engine.models import servers

    brew = tmp_path / "brew"
    brew.mkdir()
    (brew / "llama-server").write_text("")
    for name in ("BURROW_LLAMA_SERVER", "BURROW_BIN_DIR"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    monkeypatch.setattr(servers, "HOMEBREW_BIN_DIRS", (tmp_path / "missing", brew))

    monkeypatch.setattr(servers.sys, "platform", "darwin")
    assert servers.find_llama_server() == brew / "llama-server"

    monkeypatch.setattr(servers.sys, "platform", "linux")
    assert servers.find_llama_server() is None

