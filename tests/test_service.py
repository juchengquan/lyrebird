from __future__ import annotations

from pathlib import Path

import pytest
from conftest import make_skill_md

from lyrebird.errors import LyrebirdError
from lyrebird.service import LyrebirdService


@pytest.fixture
def service(tmp_path: Path) -> LyrebirdService:
    return LyrebirdService(tmp_path / "data", default_tenant="local")


def pub(
    service: LyrebirdService,
    name: str,
    version: str,
    files: dict[str, bytes] | None = None,
    tenant: str = "local",
) -> tuple[dict, bool]:
    files = files if files is not None else {"SKILL.md": make_skill_md(name)}
    return service.publish(tenant, name, version, list(files.items()))


def expect_error(code: str, fn, *args, **kwargs) -> LyrebirdError:
    with pytest.raises(LyrebirdError) as info:
        fn(*args, **kwargs)
    assert info.value.code == code
    return info.value


def test_publish_idempotent_and_conflict(service: LyrebirdService) -> None:
    manifest, created = pub(service, "pdf-redlines", "1.0.0")
    assert created is True
    assert manifest["id"] == "local/pdf-redlines"
    assert manifest["yanked"] is False
    assert manifest["frontmatter"]["name"] == "pdf-redlines"
    assert [f["path"] for f in manifest["files"]] == ["SKILL.md"]

    again, created_again = pub(service, "pdf-redlines", "1.0.0")
    assert created_again is False
    assert again["digest"] == manifest["digest"]

    changed = {"SKILL.md": make_skill_md("pdf-redlines", body="# Different\n")}
    expect_error("version_exists", pub, service, "pdf-redlines", "1.0.0", changed)


def test_publish_validation(service: LyrebirdService) -> None:
    expect_error(
        "invalid_version", service.publish, "local", "a", "1.0", [("SKILL.md", make_skill_md("a"))]
    )
    expect_error("invalid_skill", service.publish, "local", "a", "1.0.0", [("x.txt", b"x")])
    expect_error(
        "invalid_skill",
        service.publish,
        "local",
        "a",
        "1.0.0",
        [("SKILL.md", make_skill_md("a")), ("SKILL.md", make_skill_md("a"))],
    )
    expect_error(
        "invalid_skill",
        service.publish,
        "local",
        "a",
        "1.0.0",
        [("SKILL.md", make_skill_md("a")), ("../evil", b"x")],
    )
    expect_error(
        "invalid_skill",
        service.publish,
        "local",
        "a",
        "1.0.0",
        [("SKILL.md", make_skill_md("other"))],
    )
    expect_error(
        "invalid_request",
        service.publish,
        "Bad_Tenant",
        "a",
        "1.0.0",
        [("SKILL.md", make_skill_md("a"))],
    )


def test_tenants_are_isolated(service: LyrebirdService) -> None:
    pub(service, "shared", "1.0.0", tenant="local")
    pub(service, "shared", "1.0.0", tenant="acme")
    assert [s["id"] for s in service.list_skills("local")["skills"]] == ["local/shared"]
    assert [s["id"] for s in service.list_skills("acme")["skills"]] == ["acme/shared"]


def test_versioning_channels_and_yank(service: LyrebirdService) -> None:
    m1, _ = pub(service, "pdf-redlines", "1.0.0")
    m2, _ = pub(service, "pdf-redlines", "1.1.0")
    m3, _ = pub(service, "pdf-redlines", "1.0.1")

    summary = service.get_skill_summary("local", "pdf-redlines")
    assert summary["latest"] == "1.1.0"
    assert summary["versions"] == ["1.0.0", "1.0.1", "1.1.0"]
    assert summary["channels"] == {"latest": "1.1.0"}

    pub(service, "pdf-redlines", "2.0.0-beta.1")
    assert service.get_skill_summary("local", "pdf-redlines")["latest"] == "1.1.0"

    channel = service.set_channel("local", "pdf-redlines", "stable", "1.0.1")
    assert channel == {"channel": "stable", "version": "1.0.1", "digest": m3["digest"]}

    stable = service.resolve("local", selectors=["local/pdf-redlines@stable"])["skills"][0]
    assert (stable["version"], stable["digest"]) == ("1.0.1", m3["digest"])
    current = service.resolve("local")["skills"][0]
    assert (current["version"], current["digest"]) == ("1.1.0", m2["digest"])
    pre = service.resolve("local", selectors=["local/pdf-redlines@2.0.0-beta.1"])["skills"][0]
    assert pre["version"] == "2.0.0-beta.1"

    service.set_yanked("local", "pdf-redlines", "1.1.0", True)
    assert service.get_skill_summary("local", "pdf-redlines")["latest"] == "1.0.1"
    pinned = service.resolve("local", selectors=["local/pdf-redlines@1.1.0"])["skills"][0]
    assert pinned["version"] == "1.1.0"
    assert pinned["yanked"] is True
    assert pinned["digest"] == m2["digest"]
    expect_error("version_yanked", service.set_channel, "local", "pdf-redlines", "stable", "1.1.0")

    service.set_channel("local", "pdf-redlines", "legacy", "1.0.1")
    service.set_yanked("local", "pdf-redlines", "1.0.1", True)
    expect_error(
        "version_yanked",
        service.resolve,
        "local",
        selectors=["local/pdf-redlines@legacy"],
    )

    restored = service.set_yanked("local", "pdf-redlines", "1.1.0", False)
    assert restored["yanked"] is False
    assert service.get_skill_summary("local", "pdf-redlines")["latest"] == "1.1.0"
    assert (
        m1["digest"] == m2["digest"]
    )  # identical bytes -> identical content-addressed tree digest


def test_prerelease_only_has_no_latest(service: LyrebirdService) -> None:
    pub(service, "beta-only", "1.0.0-alpha.1")
    summary = service.get_skill_summary("local", "beta-only")
    assert summary["latest"] is None
    assert summary["channels"] == {"latest": None}
    assert service.resolve("local")["skills"] == []
    expect_error("version_not_found", service.resolve, "local", selectors=["local/beta-only"])


def test_channel_rules(service: LyrebirdService) -> None:
    pub(service, "a", "1.0.0")
    expect_error("invalid_channel", service.set_channel, "local", "a", "latest", "1.0.0")
    expect_error("invalid_channel", service.set_channel, "local", "a", "1.0.0", "1.0.0")
    expect_error("invalid_channel", service.set_channel, "local", "a", "Bad_Channel", "1.0.0")
    expect_error("version_not_found", service.set_channel, "local", "a", "stable", "9.9.9")
    service.set_channel("local", "a", "stable", "1.0.0")
    assert service.delete_channel("local", "a", "stable") == {"removed": "stable"}
    expect_error("channel_not_found", service.delete_channel, "local", "a", "stable")
    expect_error("skill_not_found", service.set_channel, "local", "nope", "stable", "1.0.0")


def test_bundles_and_pins(service: LyrebirdService) -> None:
    m1, _ = pub(service, "pdf-redlines", "1.0.0")
    pub(service, "pdf-redlines", "1.1.0")
    pub(service, "git-conventions", "0.3.0")

    created = service.create_bundle("local", "flock-default")
    assert created == {"tenant": "local", "name": "flock-default", "revision": 0, "pins": []}
    expect_error("bundle_exists", service.create_bundle, "local", "flock-default")
    expect_error("invalid_bundle_name", service.create_bundle, "local", "Bad_Name")

    service.set_channel("local", "pdf-redlines", "stable", "1.0.0")
    after = service.put_pin("local", "flock-default", "pdf-redlines", "stable")
    assert after["revision"] == 1
    assert after["pins"] == [
        {"id": "local/pdf-redlines", "version": "1.0.0", "digest": m1["digest"]}
    ]

    after = service.put_pin("local", "flock-default", "git-conventions", "latest")
    assert after["revision"] == 2
    assert {pin["id"] for pin in after["pins"]} == {
        "local/pdf-redlines",
        "local/git-conventions",
    }

    resolved = service.resolve("local", bundle="flock-default")
    assert resolved["bundle"] == {"name": "flock-default", "revision": 2}
    assert [entry["id"] for entry in resolved["skills"]] == [
        "local/git-conventions",
        "local/pdf-redlines",
    ]
    assert resolved["skills"][1]["version"] == "1.0.0"

    replaced = service.put_pin("local", "flock-default", "pdf-redlines", "1.1.0")
    assert replaced["revision"] == 3
    assert "version" in replaced["pins"][1]
    assert replaced["pins"][1]["version"] == "1.1.0"

    removed = service.delete_pin("local", "flock-default", "pdf-redlines")
    assert removed["revision"] == 4
    expect_error("pin_not_found", service.delete_pin, "local", "flock-default", "pdf-redlines")
    expect_error("bundle_not_found", service.delete_pin, "local", "missing", "pdf-redlines")

    expect_error("bundle_not_found", service.resolve, "local", bundle="missing")
    expect_error("skill_not_found", service.put_pin, "local", "flock-default", "nope", "latest")
    expect_error(
        "version_not_found", service.put_pin, "local", "flock-default", "pdf-redlines", "9.9.9"
    )
    expect_error(
        "channel_not_found", service.put_pin, "local", "flock-default", "pdf-redlines", "beta"
    )
    expect_error(
        "invalid_selector", service.put_pin, "local", "flock-default", "pdf-redlines", "BAD!"
    )

    listing = service.list_bundles("local")
    assert [b["name"] for b in listing["bundles"]] == ["flock-default"]


def test_resolve_modes_etag_and_selectors(service: LyrebirdService) -> None:
    m1, _ = pub(service, "pdf-redlines", "1.0.0")
    pub(service, "pdf-redlines", "1.1.0")
    pub(service, "git-conventions", "0.3.0")
    service.create_bundle("local", "b")

    all_result = service.resolve("local")
    assert all_result["bundle"] is None
    assert [e["id"] for e in all_result["skills"]] == [
        "local/git-conventions",
        "local/pdf-redlines",
    ]
    assert all_result["skills"][1]["version"] == "1.1.0"
    assert (
        all_result["skills"][1]["body_url"] == "/v1/skills/local/pdf-redlines/versions/1.1.0/body"
    )

    second = service.resolve("local")
    assert second["etag"] == all_result["etag"]
    pub(service, "git-conventions", "0.3.1")
    assert service.resolve("local")["etag"] != all_result["etag"]

    pinned = service.resolve("local", selectors=["local/pdf-redlines@1.0.0"])
    assert pinned["skills"][0]["digest"] == m1["digest"]
    asserted = service.resolve("local", selectors=[f"local/pdf-redlines@1.0.0#{m1['digest']}"])
    assert asserted["skills"][0]["version"] == "1.0.0"
    expect_error(
        "digest_mismatch",
        service.resolve,
        "local",
        selectors=["local/pdf-redlines@1.0.0#sha256:" + "0" * 64],
    )

    expect_error("invalid_request", service.resolve, "local", bundle="b", selectors=[])
    expect_error("invalid_request", service.resolve, "local", selectors=[])
    expect_error("invalid_selector", service.resolve, "local", selectors=["acme/pdf-redlines"])
    for bad in (
        "pdf-redlines",
        "local/pdf-redlines@",
        "local//x",
        "local/a b",
        "local/a@x y",
        "local/a#nope",
    ):
        expect_error("invalid_selector", service.resolve, "local", selectors=[bad])
    expect_error("skill_not_found", service.resolve, "local", selectors=["local/nope"])
    expect_error(
        "version_not_found", service.resolve, "local", selectors=["local/pdf-redlines@9.9.9"]
    )
    expect_error(
        "channel_not_found", service.resolve, "local", selectors=["local/pdf-redlines@missing"]
    )


def test_body_and_files(service: LyrebirdService) -> None:
    files = {
        "SKILL.md": make_skill_md("pdf-redlines"),
        "references/checklist.md": b"# Checklist\n",
        "scripts/blob.bin": b"\x00\x01\x02",
    }
    pub(service, "pdf-redlines", "1.0.0", files)
    manifest = service.get_version("local", "pdf-redlines", "1.0.0")
    body, info = service.get_body("local", "pdf-redlines", "1.0.0")
    assert body == files["SKILL.md"]
    assert info["digest"] == manifest["digest"]
    assert info["yanked"] is False
    ref_content, ref_info = service.get_file(
        "local", "pdf-redlines", "1.0.0", "references/checklist.md"
    )
    assert ref_content == b"# Checklist\n"
    assert ref_info["file_sha"] == next(
        f["sha256"] for f in manifest["files"] if f["path"] == "references/checklist.md"
    )
    blob_content, blob_info = service.get_file("local", "pdf-redlines", "1.0.0", "scripts/blob.bin")
    assert blob_content == b"\x00\x01\x02"
    assert blob_info["version"] == "1.0.0"
    expect_error("file_not_found", service.get_file, "local", "pdf-redlines", "1.0.0", "nope.txt")
    expect_error(
        "file_not_found", service.get_file, "local", "pdf-redlines", "1.0.0", "../SKILL.md"
    )
    expect_error("version_not_found", service.get_body, "local", "pdf-redlines", "9.9.9")
    expect_error("skill_not_found", service.get_version, "local", "nope", "1.0.0")


def test_list_search(service: LyrebirdService) -> None:
    pub(service, "alpha-skill", "1.0.0")
    pub(service, "beta-skill", "1.0.0")
    assert [s["name"] for s in service.list_skills("local", q="alpha")["skills"]] == ["alpha-skill"]
    assert [s["name"] for s in service.list_skills("local", q="BETA")["skills"]] == ["beta-skill"]
    assert service.list_skills("local", q="zzz")["skills"] == []
