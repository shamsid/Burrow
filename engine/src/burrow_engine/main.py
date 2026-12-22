"""Command-line entry point, started by the desktop shell as a sidecar.

The shell passes a fresh token in ``BURROW_TOKEN``. The engine binds
127.0.0.1 on a free port and prints one JSON line to stdout,
``{"event": "ready", "port": <port>}``, so the shell knows where to connect.
The token is never printed.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import socket
import sys
from pathlib import Path

import uvicorn

from burrow_engine import __version__, activity_log
from burrow_engine.app import create_app
from burrow_engine.config import Settings


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="burrow-engine")
    parser.add_argument("--port", type=int, default=0, help="0 picks a free port")
    parser.add_argument("--data-dir", type=Path, default=None)
    return parser.parse_args(argv)


def run_mlx_server(argv: list[str]) -> None:
    """``burrow-engine mlx-server ...``: run mlx_lm's server in this process.

    The model manager starts chat this way on Apple silicon, so a frozen engine
    doesn't need a separate Python. Arguments pass straight to mlx_lm.server.
    """
    from mlx_lm import server as mlx_server  # only installed on Apple silicon

    sys.argv = ["mlx_lm.server", *argv]
    mlx_server.main()


def main(argv: list[str] | None = None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["mlx-server"]:
        run_mlx_server(argv[1:])
        return
    args = parse_args(argv)
    token = os.environ.get("BURROW_TOKEN")
    if not token:
        sys.exit("BURROW_TOKEN must be set by the desktop shell")
    settings = Settings(port=args.port, token=token)
    if args.data_dir:
        settings.data_dir = args.data_dir

    log_path = activity_log.setup(settings.data_dir / "logs")
    logging.getLogger("burrow_engine").info(
        "Burrow engine %s starting on %s %s, Python %s. Data folder: %s. Activity log: %s",
        __version__,
        platform.system(),
        platform.machine(),
        platform.python_version(),
        settings.data_dir,
        log_path,
    )
    app = create_app(settings)
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((settings.host, settings.port))
    sock.listen(128)  # connections queue from here, so "ready" is true
    port = sock.getsockname()[1]

    config = uvicorn.Config(app, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    print(json.dumps({"event": "ready", "port": port}), flush=True)
    logging.getLogger("burrow_engine").info("Engine ready on port %d", port)
    server.run(sockets=[sock])
    logging.getLogger("burrow_engine").info("Engine stopped")


if __name__ == "__main__":
    main()
