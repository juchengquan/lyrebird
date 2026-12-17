from __future__ import annotations

import plistlib
from pathlib import Path

from lyrebird import launchd


def test_render_plist(tmp_path: Path) -> None:
    home = tmp_path / "home"
    data = plistlib.loads(launchd.render_plist(home, "/opt/python/bin/python3"))
    assert data["Label"] == "local.lyrebird"
    assert data["ProgramArguments"] == [
        "/opt/python/bin/python3",
        "-m",
        "lyrebird",
        "serve",
    ]
    assert data["WorkingDirectory"] == str(home)
    assert data["RunAtLoad"] is True
    assert data["KeepAlive"] is True
    assert data["ProcessType"] == "Interactive"
    log_file = str(home / "Library" / "Logs" / "lyrebird" / "lyrebird.log")
    assert data["StandardOutPath"] == log_file
    assert data["StandardErrorPath"] == log_file
    assert "/opt/homebrew/bin" in data["EnvironmentVariables"]["PATH"]
    assert f"{home}/.local/bin" in data["EnvironmentVariables"]["PATH"]


def test_install_and_uninstall_commands(tmp_path: Path) -> None:
    home = tmp_path / "home"
    install = launchd.install_commands(home, 501)
    assert install[0][:2] == ["/bin/launchctl", "bootout"]
    assert install[0][2] == "gui/501/local.lyrebird"
    assert install[1][:2] == ["/bin/launchctl", "bootstrap"]
    assert install[1][2] == "gui/501"
    assert install[1][3] == str(home / "Library" / "LaunchAgents" / "local.lyrebird.plist")
    assert launchd.uninstall_commands(501) == [
        ["/bin/launchctl", "bootout", "gui/501/local.lyrebird"]
    ]


def test_install_writes_plist_and_calls_launchctl(tmp_path: Path, monkeypatch) -> None:
    home = tmp_path / "home"
    calls: list[tuple[list[str], bool]] = []

    def fake_run(argv: list[str], may_fail: bool) -> bool:
        calls.append((argv, may_fail))
        return True

    monkeypatch.setattr(launchd, "_run", fake_run)
    path = launchd.install(home)
    assert path == home / "Library" / "LaunchAgents" / "local.lyrebird.plist"
    assert path.is_file()
    assert (home / "Library" / "Logs" / "lyrebird").is_dir()
    assert calls[0][1] is True  # bootout may fail
    assert calls[1][1] is True  # bootstrap first attempt
    data = plistlib.loads(path.read_bytes())
    assert data["Label"] == "local.lyrebird"

    removed = launchd.uninstall(home)
    assert removed == path
    assert not path.exists()
