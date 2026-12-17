from __future__ import annotations

import json
import socket
from pathlib import Path

from conftest import make_skill_md

from lyrebird.cli import main


def write_skill(
    root: Path,
    name: str,
    *,
    body: str = "# Instructions\n\nDo the thing.\n",
    files: dict[str, bytes] | None = None,
) -> Path:
    skill_dir = root / name
    skill_dir.mkdir(parents=True, exist_ok=True)
    (skill_dir / "SKILL.md").write_bytes(make_skill_md(name, body=body))
    for rel, content in (files or {}).items():
        path = skill_dir / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
    return skill_dir


def free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    return port


def run(url: str, *args: str) -> int:
    return main(["--url", url, *args])


def test_cli_publish_resolve_pull_cycle(live_server, tmp_path: Path, capsys) -> None:
    url = live_server
    skill_dir = write_skill(
        tmp_path / "src",
        "pdf-redlines",
        files={
            "references/checklist.md": b"# Checklist\n",
            "scripts/blob.bin": b"\x00\x01\x02",
        },
    )

    assert run(url, "publish", str(skill_dir), "--version", "1.0.0") == 0
    out = capsys.readouterr().out
    assert "published local/pdf-redlines@1.0.0" in out

    assert run(url, "list") == 0
    assert "local/pdf-redlines@1.0.0" in capsys.readouterr().out
    assert run(url, "list", "--q", "zzz") == 0
    assert "no skills" in capsys.readouterr().out

    assert run(url, "show", "local/pdf-redlines") == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["latest"] == "1.0.0"
    assert run(url, "show", "pdf-redlines", "--version", "1.0.0") == 0
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["version"] == "1.0.0"

    assert run(url, "channel", "set", "local/pdf-redlines", "stable", "1.0.0") == 0
    assert json.loads(capsys.readouterr().out)["channel"] == "stable"

    assert run(url, "bundle", "create", "flock-default") == 0
    capsys.readouterr()
    assert run(url, "bundle", "add", "flock-default", "local/pdf-redlines@stable") == 0
    bundle = json.loads(capsys.readouterr().out)
    assert bundle["revision"] == 1
    assert bundle["pins"][0]["version"] == "1.0.0"

    assert run(url, "resolve", "--bundle", "flock-default") == 0
    resolved = json.loads(capsys.readouterr().out)
    assert resolved["bundle"] == {"name": "flock-default", "revision": 1}
    assert resolved["skills"][0]["version"] == "1.0.0"

    target = tmp_path / "pulled"
    assert run(url, "pull", "flock-default", "--into", str(target)) == 0
    assert "pulled 1 skills, 3 files" in capsys.readouterr().out
    assert (target / "pdf-redlines" / "SKILL.md").read_bytes() == (
        skill_dir / "SKILL.md"
    ).read_bytes()
    assert (
        target / "pdf-redlines" / "references" / "checklist.md"
    ).read_bytes() == b"# Checklist\n"
    assert (target / "pdf-redlines" / "scripts" / "blob.bin").read_bytes() == b"\x00\x01\x02"
    lock = json.loads((target / ".lyrebird.lock.json").read_text())
    assert lock["mode"] == "bundle"
    assert lock["bundle"] == {"name": "flock-default", "revision": 1}
    assert lock["pins"] == [
        {"id": "local/pdf-redlines", "version": "1.0.0", "digest": resolved["skills"][0]["digest"]}
    ]
    assert lock["files"] == [
        "pdf-redlines/SKILL.md",
        "pdf-redlines/references/checklist.md",
        "pdf-redlines/scripts/blob.bin",
    ]

    # Publish a new version without the old resources; re-pin; pull updates and prunes.
    new_dir = write_skill(tmp_path / "src2", "pdf-redlines", body="# v1.1\n")
    assert run(url, "publish", str(new_dir), "--version", "1.1.0") == 0
    capsys.readouterr()
    assert run(url, "bundle", "add", "flock-default", "local/pdf-redlines@1.1.0") == 0
    capsys.readouterr()
    assert run(url, "pull", "flock-default", "--into", str(target)) == 0
    assert "pruned" in capsys.readouterr().out
    assert (target / "pdf-redlines" / "SKILL.md").read_bytes() == make_skill_md(
        "pdf-redlines", body="# v1.1\n"
    )
    assert not (target / "pdf-redlines" / "references").exists()
    assert not (target / "pdf-redlines" / "scripts").exists()

    assert run(url, "yank", "local/pdf-redlines@1.1.0") == 0
    assert json.loads(capsys.readouterr().out)["yanked"] is True
    assert run(url, "unyank", "local/pdf-redlines@1.1.0") == 0
    assert json.loads(capsys.readouterr().out)["yanked"] is False


def test_cli_pull_conflict_force_and_prune_removed_pin(live_server, tmp_path: Path, capsys) -> None:
    url = live_server
    first = write_skill(tmp_path / "src", "alpha")
    second = write_skill(tmp_path / "src", "beta")
    assert run(url, "publish", str(first), "--version", "1.0.0") == 0
    assert run(url, "publish", str(second), "--version", "1.0.0") == 0
    capsys.readouterr()

    assert run(url, "bundle", "create", "b") == 0
    capsys.readouterr()
    assert run(url, "bundle", "add", "b", "local/alpha") == 0
    capsys.readouterr()

    target = tmp_path / "target"
    assert run(url, "pull", "b", "--into", str(target)) == 0
    capsys.readouterr()

    untracked = target / "beta" / "SKILL.md"
    untracked.parent.mkdir(parents=True)
    untracked.write_bytes(b"my own file\n")

    assert run(url, "pull", "--all", "--into", str(target)) == 1
    err = capsys.readouterr().err
    assert "pull_conflict" in err
    assert untracked.read_bytes() == b"my own file\n"
    assert not (target / "alpha" / ".missing").exists()

    assert run(url, "pull", "--all", "--into", str(target), "--force") == 0
    capsys.readouterr()
    assert untracked.read_bytes() == (second / "SKILL.md").read_bytes()

    # Removing the pin from bundle b and pulling prunes files no longer in the bundle.
    assert run(url, "bundle", "remove", "b", "local/alpha") == 0
    capsys.readouterr()
    assert run(url, "pull", "b", "--into", str(target)) == 0
    capsys.readouterr()
    assert not (target / "alpha").exists()
    assert not (target / "beta").exists()
    lock = json.loads((target / ".lyrebird.lock.json").read_text())
    assert lock["pins"] == []
    assert lock["files"] == []


def test_cli_unreachable_and_serve_bind_guard(tmp_path: Path, capsys) -> None:
    url = f"http://127.0.0.1:{free_port()}"
    assert run(url, "list") == 1
    err = capsys.readouterr().err
    assert "daemon_unreachable" in err
    assert "lyre serve" in err

    assert (
        main(
            [
                "serve",
                "--host",
                "0.0.0.0",  # noqa: S104 - intentionally testing the refusal
                "--port",
                str(free_port()),
                "--data-dir",
                str(tmp_path / "d"),
            ]
        )
        == 2
    )
    err = capsys.readouterr().err
    assert "refusing to bind non-loopback" in err


def test_pull_digest_mismatch_fails(live_server, data_dir: Path, tmp_path: Path, capsys) -> None:
    from lyrebird.client import Client

    skill_dir = write_skill(tmp_path / "src", "alpha")
    assert run(live_server, "publish", str(skill_dir), "--version", "1.0.0") == 0
    capsys.readouterr()

    client = Client(live_server)
    manifest = client.json("GET", "/v1/skills/local/alpha/versions/1.0.0")
    body = client.raw("GET", "/v1/skills/local/alpha/versions/1.0.0/body")
    skill_entry = next(f for f in manifest["files"] if f["path"] == "SKILL.md")
    blob = data_dir / "blobs" / "sha256" / skill_entry["sha256"][:2] / skill_entry["sha256"]
    blob.write_bytes(b"X" * len(body))

    target = tmp_path / "target"
    assert run(live_server, "pull", "--all", "--into", str(target)) == 1
    err = capsys.readouterr().err
    assert "digest_mismatch" in err
    assert not (target / "alpha" / "SKILL.md").exists()


def test_cli_pull_selectors(live_server, tmp_path: Path, capsys) -> None:
    url = live_server
    alpha = write_skill(tmp_path / "src", "alpha")
    beta = write_skill(tmp_path / "src", "beta")
    assert run(url, "publish", str(alpha), "--version", "1.0.0") == 0
    assert run(url, "publish", str(beta), "--version", "0.9.0") == 0
    capsys.readouterr()

    target = tmp_path / "selected"
    assert (
        run(
            url,
            "pull",
            "--selector",
            "local/alpha@1.0.0",
            "--selector",
            "local/beta@0.9.0",
            "--into",
            str(target),
        )
        == 0
    )
    assert "pulled 2 skills, 2 files" in capsys.readouterr().out
    lock = json.loads((target / ".lyrebird.lock.json").read_text())
    assert lock["mode"] == "selectors"
    assert lock["bundle"] is None
    assert [pin["id"] for pin in lock["pins"]] == ["local/alpha", "local/beta"]
    assert lock["files"] == ["alpha/SKILL.md", "beta/SKILL.md"]
    assert (target / "alpha" / "SKILL.md").read_bytes() == (alpha / "SKILL.md").read_bytes()
    assert (target / "beta" / "SKILL.md").read_bytes() == (beta / "SKILL.md").read_bytes()

    assert run(url, "pull", "--selector", "local/alpha@1.0.0", "--all", "--into", str(target)) == 1
    assert "not several" in capsys.readouterr().err
    assert run(url, "pull", "--into", str(target)) == 1
    assert "--selector" in capsys.readouterr().err
