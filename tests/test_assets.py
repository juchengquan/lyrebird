from __future__ import annotations

import io
import json
import tarfile
import zipfile
from pathlib import Path

import pytest
from conftest import make_skill_md

from lyrebird.archive import build_archive, build_tar_gz, build_zip
from lyrebird.errors import LyrebirdError
from lyrebird.render import render_prompt_catalogue
from lyrebird.service import LyrebirdService


def _pub(service: LyrebirdService, name: str, version: str, files: dict[str, bytes] | None = None):
    files = files if files is not None else {"SKILL.md": make_skill_md(name)}
    return service.publish("local", name, version, list(files.items()))


def _read_tar(data: bytes) -> dict[str, bytes]:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        out: dict[str, bytes] = {}
        for member in tar.getmembers():
            if member.isfile():
                handle = tar.extractfile(member)
                assert handle is not None
                out[member.name] = handle.read()
        return out


def _read_zip(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        return {name: archive.read(name) for name in archive.namelist()}


def test_tar_gz_deterministic_and_roundtrip() -> None:
    files = {"b/SKILL.md": make_skill_md("b"), "a/references/x.md": b"# x\n"}
    reversed_files = dict(reversed(list(files.items())))
    one = build_tar_gz(files)
    two = build_tar_gz(reversed_files)
    assert one == two
    with tarfile.open(fileobj=io.BytesIO(one), mode="r:gz") as tar:
        members = tar.getmembers()
    assert [m.name for m in members] == ["a/references/x.md", "b/SKILL.md"]
    for member in members:
        assert member.mtime == 0
        assert member.uid == 0
        assert member.gid == 0
        assert member.mode == 0o644
        assert member.uname == ""
        assert member.gname == ""
    assert _read_tar(one) == files


def test_zip_deterministic_and_roundtrip() -> None:
    files = {"b/SKILL.md": make_skill_md("b"), "a/references/x.md": b"# x\n"}
    one = build_zip(files)
    two = build_zip(dict(reversed(list(files.items()))))
    assert one == two
    with zipfile.ZipFile(io.BytesIO(one)) as archive:
        infos = archive.infolist()
        assert [i.filename for i in infos] == ["a/references/x.md", "b/SKILL.md"]
        assert all(i.date_time == (1980, 1, 1, 0, 0, 0) for i in infos)
    assert _read_zip(one) == files


def test_build_archive_media_types_and_unknown_format() -> None:
    data, media_type = build_archive({"x/SKILL.md": b"x"}, "tar.gz")
    assert media_type == "application/gzip"
    assert _read_tar(data) == {"x/SKILL.md": b"x"}
    data, media_type = build_archive({"x/SKILL.md": b"x"}, "zip")
    assert media_type == "application/zip"
    with pytest.raises(ValueError):
        build_archive({}, "rar")


def test_render_prompt_catalogue() -> None:
    resolved = {
        "skills": [
            {
                "id": "local/pdf",
                "name": "pdf",
                "version": "1.0.0",
                "description": "Do PDF things.\nUse for PDFs.",
            }
        ]
    }
    assert render_prompt_catalogue(resolved) == (
        "## Available skills\n\n- pdf (local/pdf@1.0.0) — Do PDF things. Use for PDFs.\n"
    )
    assert render_prompt_catalogue({"skills": []}) == "## Available skills\n\n(none)\n"


def test_service_archives(tmp_path: Path) -> None:
    service = LyrebirdService(tmp_path / "data", default_tenant="local")
    alpha_files = {
        "SKILL.md": make_skill_md("alpha"),
        "references/guide.md": b"# Guide\n",
    }
    manifest, _ = _pub(service, "alpha", "1.0.0", alpha_files)
    _pub(service, "beta", "0.9.0")

    files, info = service.get_skill_archive("local", "alpha", "1.0.0")
    assert info["digest"] == manifest["digest"]
    assert info["yanked"] is False
    assert set(files) == {"alpha/SKILL.md", "alpha/references/guide.md"}
    assert files["alpha/SKILL.md"] == alpha_files["SKILL.md"]

    service.set_yanked("local", "alpha", "1.0.0", True)
    yanked_files, yanked_info = service.get_skill_archive("local", "alpha", "1.0.0")
    assert yanked_info["yanked"] is True
    assert yanked_files == files

    service.create_bundle("local", "dev")
    service.put_pin("local", "dev", "alpha", "1.0.0")
    service.put_pin("local", "dev", "beta", "latest")
    bundle_files, bundle_info = service.get_bundle_archive("local", "dev")
    assert bundle_info["bundle"] == {"name": "dev", "revision": 2}
    assert set(bundle_files) == {
        "alpha/SKILL.md",
        "alpha/references/guide.md",
        "beta/SKILL.md",
        ".lyrebird.lock.json",
    }
    lock = json.loads(bundle_files[".lyrebird.lock.json"])
    assert lock["mode"] == "bundle"
    assert lock["bundle"] == {"name": "dev", "revision": 2}
    assert [pin["id"] for pin in lock["pins"]] == ["local/alpha", "local/beta"]
    assert lock["files"] == sorted(k for k in bundle_files if k != ".lyrebird.lock.json")

    with pytest.raises(LyrebirdError) as exc:
        service.get_bundle_archive("local", "missing")
    assert exc.value.code == "bundle_not_found"
