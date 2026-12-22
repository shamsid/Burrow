"""Local model servers (M1-14, M1-15): one process per role, on 127.0.0.1 only.

* ``embedding`` and ``reranker``: llama.cpp's ``llama-server`` with the
  built-in Qwen3 models. They start with the engine once downloaded, and the
  import queue's waiting files continue as soon as the embedding server is up.
* ``chat``: ``llama-server`` everywhere, or ``mlx_lm.server`` on Apple silicon
  when MLX is available (falling back to llama.cpp on Metal when a GGUF copy is
  there). It starts on first use and stops after 10 idle minutes.

Each llama-server gets a random port and a random API key, so only the engine
can call it. ``mlx_lm.server`` has no key; it listens on 127.0.0.1 only.

Where the binaries come from, in order: ``BURROW_LLAMA_SERVER`` (a file),
``BURROW_BIN_DIR`` (the folder the desktop shell installed them in), the
folder of a frozen engine, ``PATH``, then Homebrew's folders on macOS (an app
opened from Finder doesn't get the terminal's ``PATH``).
"""

from __future__ import annotations

import importlib.util
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from burrow_engine import catalogue
from burrow_engine.config import Settings
from burrow_engine.hardware import is_apple_silicon
from burrow_engine.ingest.embedder import HttpEmbedder
from burrow_engine.models.chat import HttpChatModel
from burrow_engine.models.reranker import HttpReranker

log = logging.getLogger("burrow.servers")

ROLES = ("embedding", "reranker", "chat")
CHAT_IDLE_S = 10 * 60
START_TIMEOUT_S = 300
EMBED_BATCH = 8192

STOPPED_UNEXPECTEDLY = "stopped unexpectedly. This computer may be low on memory."


class ServerUnavailable(RuntimeError):
    """No server can run for this role right now; the message says why."""


@dataclass
class Server:
    role: str
    model_id: str
    engine: str  # "llama.cpp" or "mlx"
    proc: subprocess.Popen
    port: int
    api_key: str | None
    log_path: Path
    state: str = "starting"  # starting, running, stopped, crashed
    error: str | None = None
    last_used: float = field(default_factory=time.monotonic)
    stopping: bool = False

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# Where Homebrew puts programs on Apple silicon and on Intel Macs.
HOMEBREW_BIN_DIRS = (Path("/opt/homebrew/bin"), Path("/usr/local/bin"))


def find_llama_server() -> Path | None:
    exe = "llama-server.exe" if os.name == "nt" else "llama-server"
    explicit = os.environ.get("BURROW_LLAMA_SERVER")
    if explicit:
        return Path(explicit) if Path(explicit).is_file() else None
    folders = []
    if os.environ.get("BURROW_BIN_DIR"):
        folders.append(Path(os.environ["BURROW_BIN_DIR"]))
    if getattr(sys, "frozen", False):
        folders.append(Path(sys.executable).parent)
    for folder in folders:
        for candidate in (folder / exe, folder / "llama" / exe):
            if candidate.is_file():
                return candidate
    found = shutil.which("llama-server")
    if found:
        return Path(found)
    if sys.platform == "darwin":
        for folder in HOMEBREW_BIN_DIRS:
            if (folder / exe).is_file():
                return folder / exe
    return None


def mlx_available() -> bool:
    """MLX runs chat on Apple silicon when mlx-lm is installed with the engine."""
    if os.environ.get("BURROW_DISABLE_MLX"):
        return False
    return is_apple_silicon() and importlib.util.find_spec("mlx_lm") is not None


# mlx_lm.server loads whatever a request names as "model", from Hugging Face if
# it isn't a folder on disk. This name means the model it was started with.
MLX_DEFAULT_MODEL = "default_model"


def mlx_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "mlx-server"]
    return [sys.executable, "-m", "burrow_engine.main", "mlx-server"]


class ServerManager:
    def __init__(
        self,
        settings: Settings,
        ready_path: Callable[[str], Path | None],
        chat_model_id: Callable[[], str | None],
        set_embedder: Callable[[HttpEmbedder | None], None] | None = None,
    ):
        self.settings = settings
        self.ready_path = ready_path
        self.chat_model_id = chat_model_id
        self.set_embedder = set_embedder
        self._servers: dict[str, Server] = {}
        self._errors: dict[str, str] = {}  # last failure per role, shown on the Models screen
        self._lock = threading.RLock()
        self._starting: set[str] = set()
        self._stop = threading.Event()
        self._monitor: threading.Thread | None = None

    # Life cycle --------------------------------------------------------------

    def run(self) -> None:
        """Start the monitor and the search servers whose models are ready."""
        if self._monitor is None:
            self._stop.clear()
            self._monitor = threading.Thread(target=self._watch, name="burrow-servers", daemon=True)
            self._monitor.start()
        for role in ("embedding", "reranker"):
            self.start_in_background(role)

    def stop_all(self) -> None:
        self._stop.set()
        for role in list(self._servers):
            self.stop(role)
        if self._monitor is not None:
            self._monitor.join(5)
            self._monitor = None

    def model_ready(self, model_id: str) -> None:
        """Called when a download finishes: search servers start straight away."""
        model = catalogue.get(model_id)
        if model and model["role"] in ("embedding", "reranker"):
            self.start_in_background(model["role"])

    def model_removed(self, model_id: str) -> None:
        for role, server in list(self._servers.items()):
            if server.model_id == model_id:
                self.stop(role)

    def chat_model_changed(self) -> None:
        server = self._servers.get("chat")
        if server and server.model_id != self.chat_model_id():
            self.stop("chat")

    # Starting and stopping ---------------------------------------------------

    def start_in_background(self, role: str) -> None:
        with self._lock:
            model_id, path = self._model_for(role)
            if not model_id or path is None or role in self._starting:
                return  # nothing downloaded yet, or already starting
            self._starting.add(role)  # so the screen shows "starting" straight away

        def go():
            try:
                self.ensure(role)
            except ServerUnavailable as exc:
                log.warning("%s server not started: %s", role, exc)
            finally:
                self._starting.discard(role)

        threading.Thread(target=go, name=f"burrow-start-{role}", daemon=True).start()

    def ensure(self, role: str) -> Server:
        """The running server for this role, started if needed (blocks until healthy)."""
        with self._lock:
            server = self._servers.get(role)
            if server and server.state == "running" and server.proc.poll() is None:
                server.last_used = time.monotonic()
                return server
            if server:
                self._terminate(server)
            self._starting.add(role)
        try:
            server = self._start(role)
        except ServerUnavailable as exc:
            self._errors[role] = str(exc)
            raise
        finally:
            self._starting.discard(role)
        self._errors.pop(role, None)
        if role == "embedding" and self.set_embedder:
            self.set_embedder(HttpEmbedder(server.base_url, server.model_id, server.api_key))
        return server

    def restart(self, role: str) -> Server:
        self.stop(role)
        return self.ensure(role)

    def stop(self, role: str) -> None:
        with self._lock:
            server = self._servers.pop(role, None)
        if server:
            log.info("Stopping the %s server", role)
            self._terminate(server)
        if role == "embedding" and self.set_embedder:
            self.set_embedder(None)

    def reranker(self) -> HttpReranker:
        server = self.ensure("reranker")
        return HttpReranker(server.base_url, server.model_id, server.api_key)

    def reranker_if_ready(self) -> HttpReranker | None:
        """The reranker for a search, or None when search should go on without it.

        None when its model isn't downloaded, or when its server already failed
        (the Models screen offers Restart), so a search never waits on a
        server that won't start, and never marks one failed that never ran.
        """
        _, path = self._model_for("reranker")
        if path is None or not path.exists() or "reranker" in self._errors:
            return None
        try:
            return self.reranker()
        except ServerUnavailable:
            return None

    def chat_model(self) -> HttpChatModel:
        """The chat model, started if needed (M1-14: it starts on first use).

        Raises ServerUnavailable with a reason the screens can show.
        """
        server = self.ensure("chat")
        model = catalogue.get(server.model_id) or {}

        def touch() -> None:
            server.last_used = time.monotonic()  # a long answer isn't idle time

        return HttpChatModel(
            server.base_url,
            server.model_id,
            int(model.get("context_length") or 8192),
            server.api_key,
            on_use=touch,
            log_path=server.log_path,
            request_model=MLX_DEFAULT_MODEL if server.engine == "mlx" else None,
        )

    def _model_for(self, role: str) -> tuple[str | None, Path | None]:
        if role == "chat":
            model_id = self.chat_model_id()
        else:
            model_id = next((m["id"] for m in catalogue.load() if m["role"] == role), None)
        if not model_id:
            return None, None
        return model_id, self.ready_path(model_id)

    def _start(self, role: str) -> Server:
        model_id, path = self._model_for(role)
        if not model_id:
            raise ServerUnavailable("Choose a chat model first.")
        if path is None or not path.exists():
            raise ServerUnavailable("The model isn't downloaded yet.")
        model = catalogue.get(model_id) or {"context_length": 8192}
        engine = "mlx" if path.is_dir() else "llama.cpp"
        if engine == "mlx" and not mlx_available():
            fallback = next(iter(sorted((path.parent / "gguf").glob("*.gguf"))), None)
            if fallback is None:
                raise ServerUnavailable("MLX isn't available on this computer.")
            path, engine = fallback, "llama.cpp"
        log.info("Starting the %s server: %s with %s", role, model_id, engine)
        try:
            return self._launch(role, model_id, model, path, engine)
        except ServerUnavailable:
            if engine != "mlx":
                raise
            # llama.cpp on Metal is the fallback when MLX won't start.
            fallback = next(iter(sorted((path.parent / "gguf").glob("*.gguf"))), None)
            if fallback is None:
                raise
            log.warning("MLX failed for %s; falling back to llama.cpp", model_id)
            return self._launch(role, model_id, model, fallback, "llama.cpp")

    def _launch(self, role: str, model_id: str, model: dict, path: Path, engine: str) -> Server:
        port = free_port()
        if engine == "mlx":
            api_key = None
            cmd = mlx_command() + [
                "--model",
                str(path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
            ]
        else:
            binary = find_llama_server()
            if binary is None:
                raise ServerUnavailable("Burrow's model server (llama-server) isn't installed.")
            api_key = secrets.token_urlsafe(24)
            cmd = [
                str(binary),
                "-m",
                str(path),
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--api-key",
                api_key,
                "--alias",
                model_id,
                "-ngl",
                "999",
            ]
            ctx = str(model.get("context_length") or 8192)
            if role == "embedding":
                cmd += [
                    "--embedding",
                    "--pooling",
                    "last",
                    "-c",
                    ctx,
                    "-b",
                    str(EMBED_BATCH),
                    "-ub",
                    str(EMBED_BATCH),
                ]
            elif role == "reranker":
                cmd += ["--rerank", "-c", ctx, "-b", str(EMBED_BATCH), "-ub", str(EMBED_BATCH)]
            else:
                cmd += ["-c", ctx, "--jinja"]
        log_path = self.settings.data_dir / "logs" / f"{role}-server.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_file = log_path.open("ab")
        env = {k: v for k, v in os.environ.items() if k != "BURROW_TOKEN"}
        env["HF_HUB_OFFLINE"] = "1"  # the server never fetches anything itself
        try:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=log_file, stderr=subprocess.STDOUT, env=env
            )
        except OSError as exc:
            raise ServerUnavailable(f"The model server couldn't start: {exc.strerror}.") from exc
        finally:
            log_file.close()
        server = Server(role, model_id, engine, proc, port, api_key, log_path)
        with self._lock:
            self._servers[role] = server
        self._wait_healthy(server)
        server.state = "running"
        server.last_used = time.monotonic()
        log.info("%s server ready on port %d (%s, %s)", role, port, model_id, engine)
        return server

    def _wait_healthy(self, server: Server) -> None:
        deadline = time.monotonic() + START_TIMEOUT_S
        with httpx.Client(timeout=2.0, trust_env=False) as client:
            while time.monotonic() < deadline and not self._stop.is_set():
                if server.proc.poll() is not None:
                    tail = _tail(server.log_path)
                    self._forget(server)
                    raise ServerUnavailable(
                        f"The model server stopped while loading{': ' + tail if tail else '.'}"
                    )
                try:
                    if client.get(f"{server.base_url}/health").status_code == 200:
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
        self._terminate(server)
        self._forget(server)
        raise ServerUnavailable("The model server didn't finish loading in time.")

    def _forget(self, server: Server) -> None:
        with self._lock:
            if self._servers.get(server.role) is server:
                del self._servers[server.role]

    def _terminate(self, server: Server) -> None:
        server.stopping = True
        server.state = "stopped"
        if server.proc.poll() is None:
            server.proc.terminate()
            try:
                server.proc.wait(10)
            except subprocess.TimeoutExpired:
                server.proc.kill()
                server.proc.wait(5)

    # Watching ----------------------------------------------------------------

    def _watch(self) -> None:
        while not self._stop.wait(1.0):
            for role, server in list(self._servers.items()):
                if (
                    server.state == "running"
                    and server.proc.poll() is not None
                    and not server.stopping
                ):
                    name = (catalogue.get(server.model_id) or {}).get("name", server.model_id)
                    server.state = "crashed"
                    server.error = f"{name} {STOPPED_UNEXPECTEDLY}"
                    log.warning("%s server exited with %s", role, server.proc.returncode)
                    if role == "embedding" and self.set_embedder:
                        self.set_embedder(None)
                elif (
                    role == "chat"
                    and server.state == "running"
                    and time.monotonic() - server.last_used > CHAT_IDLE_S
                ):
                    log.info("Stopping the idle chat server")
                    self.stop("chat")

    def describe(self) -> dict[str, dict]:
        out = {}
        for role in ROLES:
            server = self._servers.get(role)
            if role in self._starting:
                state = {"state": "starting", "error": None}
            elif server is None:
                error = self._errors.get(role)
                state = {"state": "failed" if error else "stopped", "error": error}
            else:
                state = {"state": server.state, "error": server.error}
            state["model_id"] = server.model_id if server else None
            state["engine"] = server.engine if server else None
            out[role] = state
        return out

    def runtime(self) -> dict:
        return {"llama_server": find_llama_server() is not None, "mlx": mlx_available()}

def _tail(path: Path, lines: int = 3) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            last = deque((ln.strip() for ln in fh if ln.strip()), maxlen=lines)
    except OSError:
        return ""
    return " / ".join(last)[-300:]
