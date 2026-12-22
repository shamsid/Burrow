"""Test helpers for the model manager: a file server that speaks HTTP Range and
can drop connections, a fake catalogue pointing at it, and a fake llama-server."""

from __future__ import annotations

import hashlib
import os
import stat
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


class FileServer:
    def __init__(self):
        self.files: dict[str, bytes] = {}
        self.ranges: list[str | None] = []
        self.cut_after: int | None = None  # drop the next response after this many bytes
        self.ignore_range = False
        self.delay_per_chunk = 0.0
        self.status: int | None = None  # force an error status
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                outer.ranges.append(self.headers.get("Range"))
                body = outer.files.get(self.path)
                if outer.status:
                    self.send_response(outer.status)
                    self.end_headers()
                    return
                if body is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                start = 0
                rng = self.headers.get("Range")
                if rng and not outer.ignore_range:
                    start = int(rng.split("=")[1].split("-")[0])
                    if start >= len(body):
                        self.send_response(416)
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(body) - 1}/{len(body)}")
                else:
                    self.send_response(200)
                part = body[start:]
                self.send_header("Content-Length", str(len(part)))
                self.end_headers()
                cut, outer.cut_after = outer.cut_after, None
                sent = 0
                step = 64 * 1024
                while sent < len(part):
                    piece = part[sent : sent + step]
                    if cut is not None and sent + len(piece) > cut:
                        self.wfile.write(piece[: cut - sent])
                        self.wfile.flush()
                        self.connection.close()  # drop mid-file, like a lost connection
                        return
                    self.wfile.write(piece)
                    sent += len(piece)
                    if outer.delay_per_chunk:
                        time.sleep(outer.delay_per_chunk)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.httpd.daemon_threads = True
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def file_entry(name: str, data: bytes, kind: str = "sha256") -> dict:
    if kind == "sha256":
        return {"name": name, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    blob = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
    return {"name": name, "size": len(data), "git_sha1": blob}


def fake_catalogue(server: FileServer, chat_size: int = 3 * 1024 * 1024) -> list[dict]:
    """Three tiny models whose files are served by ``server``."""
    chat = os.urandom(chat_size)
    embed = os.urandom(200_000)
    rerank = os.urandom(150_000)
    mlx_config = b'{"model_type": "tiny"}'
    server.files.update(
        {
            "/t/chat/resolve/main/chat.gguf": chat,
            "/t/embed/resolve/main/embed.gguf": embed,
            "/t/rerank/resolve/main/rerank.gguf": rerank,
            "/t/chat-mlx/resolve/main/config.json": mlx_config,
            "/t/chat-mlx/resolve/main/model.safetensors": chat,
        }
    )
    return [
        {
            "id": "tiny-chat",
            "name": "Tiny Chat",
            "role": "chat",
            "blurb": "For tests.",
            "context_length": 2048,
            "formats": {
                "gguf": {
                    "repo": "t/chat",
                    "revision": "main",
                    "files": [file_entry("chat.gguf", chat)],
                },
                "mlx": {
                    "repo": "t/chat-mlx",
                    "revision": "main",
                    "files": [
                        file_entry("config.json", mlx_config, "git"),
                        file_entry("model.safetensors", chat),
                    ],
                },
            },
        },
        {
            "id": "tiny-embed",
            "name": "Tiny Embed",
            "role": "embedding",
            "built_in": True,
            "blurb": "Finds passages by meaning.",
            "context_length": 2048,
            "formats": {
                "gguf": {
                    "repo": "t/embed",
                    "revision": "main",
                    "files": [file_entry("embed.gguf", embed)],
                }
            },
        },
        {
            "id": "tiny-rerank",
            "name": "Tiny Rerank",
            "role": "reranker",
            "built_in": True,
            "blurb": "Puts the best passage first.",
            "context_length": 2048,
            "formats": {
                "gguf": {
                    "repo": "t/rerank",
                    "revision": "main",
                    "files": [file_entry("rerank.gguf", rerank)],
                }
            },
        },
    ]


FAKE_LLAMA_SERVER = r'''
"""A stand-in for llama-server: same flags, same routes, toy answers."""
import argparse, hashlib, json, math, sys
from http.server import BaseHTTPRequestHandler, HTTPServer

p = argparse.ArgumentParser()
p.add_argument("-m"); p.add_argument("--host"); p.add_argument("--port", type=int)
p.add_argument("--api-key"); p.add_argument("--alias"); p.add_argument("-ngl")
p.add_argument("-c"); p.add_argument("-b"); p.add_argument("-ub"); p.add_argument("--pooling")
p.add_argument("--embedding", action="store_true"); p.add_argument("--rerank", action="store_true")
p.add_argument("--jinja", action="store_true")
a = p.parse_args()
open(a.m, "rb").close()  # the model file must exist
print("args", json.dumps(sys.argv[1:]), flush=True)

def vec(t):
    v = [0.0] * 16
    for w in t.lower().split():
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 16] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]

class H(BaseHTTPRequestHandler):
    def log_message(self, *x): pass
    def reply(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        if self.path == "/health": return self.reply(200, {"status": "ok"})
        self.reply(404, {})
    def do_POST(self):
        if self.headers.get("Authorization") != f"Bearer {a.api_key}":
            return self.reply(401, {"error": "bad key"})
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/v1/embeddings" and a.embedding:
            data = [{"index": i, "embedding": vec(t)} for i, t in enumerate(body["input"])]
            return self.reply(200, {"data": data, "model": a.alias})
        if self.path == "/v1/rerank" and a.rerank:
            q = set(body["query"].lower().split())
            res = [{"index": i, "relevance_score": len(q & set(d.lower().split())) / (len(q) or 1)}
                   for i, d in enumerate(body["documents"])]
            return self.reply(200, {"results": res})
        if self.path == "/tokenize":
            return self.reply(200, {"tokens": list(range(len(body["content"].split())))})
        if self.path == "/v1/chat/completions" and body.get("stream"):
            self.send_response(200); self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for piece in ["The notice ", "period is ", "two months [1]."]:
                chunk = {"choices": [{"delta": {"content": piece}}]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode()); self.wfile.flush()
            self.wfile.write(b"data: [DONE]\n\n"); self.wfile.flush()
            return
        if self.path == "/v1/chat/completions":
            return self.reply(200, {"choices": [{"message": {"role": "assistant", "content": "ok"}}]})
        self.reply(404, {})

HTTPServer((a.host, a.port), H).serve_forever()
'''


def write_fake_llama_server(folder: Path) -> Path:
    script = folder / "llama-server"
    script.write_text(f"#!{sys.executable}\n{FAKE_LLAMA_SERVER}")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script

