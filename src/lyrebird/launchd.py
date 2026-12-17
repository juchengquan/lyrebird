"""macOS launchd agent management: local.lyrebird (modeled on Flock's ops/service.ts)."""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

LABEL = "local.lyrebird"
LAUNCHCTL = "/bin/launchctl"


def plist_path(home: str | Path) -> Path:
    return Path(home) / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_dir(home: str | Path) -> Path:
    return Path(home) / "Library" / "Logs" / "lyrebird"


def render_plist(home: str | Path, python: str | None = None) -> bytes:
    """Render the launchd agent plist as XML bytes."""
    home_path = Path(home)
    python_exe = python or sys.executable
    log_file = str(log_dir(home_path) / "lyrebird.log")
    data = {
        "Label": LABEL,
        "ProgramArguments": [python_exe, "-m", "lyrebird", "serve"],
        "WorkingDirectory": str(home_path),
        "EnvironmentVariables": {
            "PATH": (
                f"/opt/homebrew/bin:{home_path}/.local/bin:"
                "/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
            )
        },
        "ProcessType": "Interactive",
        "RunAtLoad": True,
        "KeepAlive": True,
        "StandardOutPath": log_file,
        "StandardErrorPath": log_file,
    }
    return plistlib.dumps(data, fmt=plistlib.FMT_XML, sort_keys=False)


def install_commands(home: str | Path, uid: int) -> list[list[str]]:
    return [
        [LAUNCHCTL, "bootout", f"gui/{uid}/{LABEL}"],
        [LAUNCHCTL, "bootstrap", f"gui/{uid}", str(plist_path(home))],
    ]


def uninstall_commands(uid: int) -> list[list[str]]:
    return [[LAUNCHCTL, "bootout", f"gui/{uid}/{LABEL}"]]


def _run(argv: list[str], may_fail: bool) -> bool:
    result = subprocess.run(  # noqa: S603  # fixed argv list, never a shell
        argv,
        stdout=subprocess.DEVNULL if may_fail else None,
        stderr=subprocess.DEVNULL if may_fail else None,
        check=False,
    )
    if result.returncode != 0 and not may_fail:
        raise RuntimeError(f"{' '.join(argv)} exited {result.returncode}")
    return result.returncode == 0


def install(home: str | Path | None = None) -> Path:
    home_path = Path(home).expanduser() if home is not None else Path.home()
    uid = os.getuid()
    log_dir(home_path).mkdir(parents=True, exist_ok=True)
    plist_path(home_path).parent.mkdir(parents=True, exist_ok=True)
    plist_path(home_path).write_bytes(render_plist(home_path))
    bootout, bootstrap = install_commands(home_path, uid)
    _run(bootout, may_fail=True)
    ok = False
    for attempt in range(10):
        if _run(bootstrap, may_fail=True):
            ok = True
            break
        if attempt < 9:
            time.sleep(0.5)
    if not ok:
        _run(bootstrap, may_fail=False)
    return plist_path(home_path)


def uninstall(home: str | Path | None = None) -> Path:
    home_path = Path(home).expanduser() if home is not None else Path.home()
    uid = os.getuid()
    for argv in uninstall_commands(uid):
        _run(argv, may_fail=True)
    path = plist_path(home_path)
    if path.exists():
        path.unlink()
    return path


def is_loaded(uid: int | None = None) -> bool:
    uid_value = os.getuid() if uid is None else uid
    result = subprocess.run(  # noqa: S603  # fixed argv list, never a shell
        [LAUNCHCTL, "print", f"gui/{uid_value}/{LABEL}"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=False,
    )
    return result.returncode == 0
