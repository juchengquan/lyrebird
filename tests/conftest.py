from __future__ import annotations

import base64
import socket
import threading
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
import uvicorn
from fastapi.testclient import TestClient

from lyrebird.api import create_app


def make_skill_md(
    name: str,
    description: str | None = None,
    *,
    body: str = "# Instructions\n\nDo the thing.\n",
    extra: str = "",
) -> bytes:
    desc = description or f"Handle {name} tasks. Use when the user asks about {name}."
    return f"---\nname: {name}\ndescription: {desc}\n{extra}---\n\n{body}".encode()


def encode_files(files: dict[str, bytes]) -> list[dict[str, str]]:
    return [
        {"path": path, "content_base64": base64.b64encode(content).decode("ascii")}
        for path, content in files.items()
    ]


@pytest.fixture(autouse=True)
def isolate_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("LYREBIRD_CONFIG", str(tmp_path / "no-config.toml"))
    for var in (
        "LYREBIRD_URL",
        "LYREBIRD_TENANT",
        "LYREBIRD_HOST",
        "LYREBIRD_PORT",
        "LYREBIRD_DATA_DIR",
    ):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "data"


@pytest.fixture
def app(data_dir: Path):
    return create_app(data_dir=data_dir, default_tenant="local")


@pytest.fixture
def client(app) -> TestClient:
    return TestClient(app)


@contextmanager
def run_live_server(data_dir: Path, tenant: str = "local") -> Generator[str, None, None]:
    app = create_app(data_dir=data_dir, default_tenant=tenant)
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 10
    while not server.started and time.time() < deadline:
        time.sleep(0.02)
    if not server.started:
        raise RuntimeError("live server did not start")
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)


@pytest.fixture
def live_server(data_dir: Path) -> Iterator[str]:
    with run_live_server(data_dir) as url:
        yield url
