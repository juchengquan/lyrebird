from __future__ import annotations

from lyrebird.config import Config, load_config


def test_defaults(monkeypatch, tmp_path) -> None:
    monkeypatch.setenv("LYREBIRD_CONFIG", str(tmp_path / "missing.toml"))
    cfg = load_config()
    assert cfg.server_url == "http://127.0.0.1:8788"
    assert cfg.tenant == "local"
    assert cfg.port == 8788
    assert cfg.data_dir == Config().data_dir


def test_toml_and_env(monkeypatch, tmp_path) -> None:
    path = tmp_path / "config.toml"
    path.write_text(
        'server_url = "http://127.0.0.1:9000/"\n'
        'tenant = "acme"\n'
        "port = 9000\n"
        'data_dir = "/tmp/lyrebird-alt"\n'
        'unknown = "ignored"\n',
        encoding="utf-8",
    )
    cfg = load_config(path)
    assert cfg.server_url == "http://127.0.0.1:9000"
    assert cfg.tenant == "acme"
    assert cfg.port == 9000
    assert str(cfg.data_dir) == "/tmp/lyrebird-alt"

    monkeypatch.setenv("LYREBIRD_URL", "http://127.0.0.1:9100")
    monkeypatch.setenv("LYREBIRD_TENANT", "beta")
    cfg2 = load_config(path)
    assert cfg2.server_url == "http://127.0.0.1:9100"
    assert cfg2.tenant == "beta"
