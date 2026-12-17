"""Configuration: ~/.config/lyrebird/config.toml, LYREBIRD_* env vars, defaults."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_SERVER_URL = "http://127.0.0.1:8788"
DEFAULT_TENANT = "local"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8788


def default_config_path() -> Path:
    return Path.home() / ".config" / "lyrebird" / "config.toml"


def default_data_dir() -> Path:
    return Path.home() / ".local" / "share" / "lyrebird"


@dataclass
class Config:
    server_url: str = DEFAULT_SERVER_URL
    tenant: str = DEFAULT_TENANT
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    data_dir: Path = field(default_factory=default_data_dir)


def load_config(config_path: Path | None = None) -> Config:
    """Read config.toml (if present), then apply LYREBIRD_* env overrides."""
    path = config_path or Path(os.environ.get("LYREBIRD_CONFIG", str(default_config_path())))
    values: dict[str, object] = {}
    if path.is_file():
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as exc:
            raise ValueError(f"cannot read config {path}: {exc}") from exc
        known = {"server_url", "tenant", "host", "port", "data_dir"}
        values = {k: v for k, v in raw.items() if k in known}

    def env(name: str) -> str | None:
        value = os.environ.get(name)
        return value if value not in (None, "") else None

    if (value := env("LYREBIRD_URL")) is not None:
        values["server_url"] = value
    if (value := env("LYREBIRD_TENANT")) is not None:
        values["tenant"] = value
    if (value := env("LYREBIRD_HOST")) is not None:
        values["host"] = value
    if (value := env("LYREBIRD_PORT")) is not None:
        values["port"] = value
    if (value := env("LYREBIRD_DATA_DIR")) is not None:
        values["data_dir"] = value

    data_dir = Path(str(values.pop("data_dir", default_data_dir()))).expanduser()
    port_raw = values.pop("port", DEFAULT_PORT)
    if isinstance(port_raw, bool) or not isinstance(port_raw, (int, str)):
        raise ValueError(f"invalid port: {port_raw!r}")
    try:
        port = int(port_raw)
    except ValueError as exc:
        raise ValueError(f"invalid port: {port_raw!r}") from exc

    return Config(
        server_url=str(values.get("server_url", DEFAULT_SERVER_URL)).rstrip("/"),
        tenant=str(values.get("tenant", DEFAULT_TENANT)),
        host=str(values.get("host", DEFAULT_HOST)),
        port=port,
        data_dir=data_dir,
    )
