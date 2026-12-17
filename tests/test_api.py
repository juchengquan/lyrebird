from __future__ import annotations

from conftest import encode_files, make_skill_md


def publish(client, name="pdf-redlines", version="1.0.0", files=None, tenant="local"):
    files = files if files is not None else {"SKILL.md": make_skill_md(name)}
    return client.post(
        f"/v1/skills/{tenant}/{name}/versions",
        json={"version": version, "files": encode_files(files)},
    )


def test_health(client) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": "0.1.0", "db": "ok"}


def test_publish_statuses_and_error_envelope(client) -> None:
    first = publish(client)
    assert first.status_code == 201
    manifest = first.json()
    assert manifest["id"] == "local/pdf-redlines"
    assert manifest["digest"].startswith("sha256:")

    again = publish(client)
    assert again.status_code == 200
    assert again.json()["digest"] == manifest["digest"]

    conflict = publish(
        client, files={"SKILL.md": make_skill_md("pdf-redlines", body="# Changed\n")}
    )
    assert conflict.status_code == 409
    body = conflict.json()
    assert body["error"]["code"] == "version_exists"
    assert body["error"]["details"]["version"] == "1.0.0"

    bad_skill = publish(client, files={"SKILL.md": b"no frontmatter"})
    assert bad_skill.status_code == 422
    assert bad_skill.json()["error"]["code"] == "invalid_skill"

    bad_b64 = client.post(
        "/v1/skills/local/x/versions",
        json={
            "version": "1.0.0",
            "files": [{"path": "SKILL.md", "content_base64": "!!!not-base64"}],
        },
    )
    assert bad_b64.status_code == 422
    assert bad_b64.json()["error"]["code"] == "invalid_request"

    extra = client.post(
        "/v1/skills/local/x/versions",
        json={"version": "1.0.0", "files": [], "unexpected": True},
    )
    assert extra.status_code == 422
    assert extra.json()["error"]["code"] == "invalid_request"
    assert extra.json()["error"]["details"]["errors"]

    malformed = client.post(
        "/v1/resolve", content=b"{bad json", headers={"Content-Type": "application/json"}
    )
    assert malformed.status_code == 400
    assert malformed.json()["error"]["code"] == "invalid_request"


def test_browse_show_and_envelope_404(client) -> None:
    publish(client)
    listing = client.get("/v1/skills")
    assert listing.status_code == 200
    assert listing.json()["skills"][0]["id"] == "local/pdf-redlines"
    assert client.get("/v1/skills", params={"q": "zzz"}).json()["skills"] == []

    summary = client.get("/v1/skills/local/pdf-redlines")
    assert summary.status_code == 200
    assert summary.json()["channels"] == {"latest": "1.0.0"}

    manifest = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0")
    assert manifest.status_code == 200
    assert manifest.json()["frontmatter"]["name"] == "pdf-redlines"

    missing = client.get("/v1/skills/local/nope")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "skill_not_found"

    missing_version = client.get("/v1/skills/local/pdf-redlines/versions/9.9.9")
    assert missing_version.status_code == 404
    assert missing_version.json()["error"]["code"] == "version_not_found"

    unknown_route = client.get("/nope")
    assert unknown_route.status_code == 404
    assert unknown_route.json()["error"]["code"] == "not_found"


def test_body_and_files_endpoints(client) -> None:
    files = {
        "SKILL.md": make_skill_md("pdf-redlines"),
        "references/checklist.md": b"# Checklist\n",
        "scripts/blob.bin": b"\x00\x01\x02",
    }
    publish(client, files=files)
    manifest = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0").json()
    skill_entry = next(f for f in manifest["files"] if f["path"] == "SKILL.md")

    body = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/body")
    assert body.status_code == 200
    assert body.content == files["SKILL.md"]
    assert body.headers["content-type"].startswith("text/markdown")
    assert body.headers["etag"] == f'"{skill_entry["sha256"]}"'
    assert body.headers["x-lyrebird-version"] == "1.0.0"
    assert body.headers["x-lyrebird-digest"] == manifest["digest"]
    assert body.headers["x-lyrebird-yanked"] == "false"

    ref = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/files/references/checklist.md")
    assert ref.status_code == 200
    assert ref.content == b"# Checklist\n"

    blob = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/files/scripts/blob.bin")
    assert blob.status_code == 200
    assert blob.content == b"\x00\x01\x02"
    assert blob.headers["content-type"].startswith("application/octet-stream")

    missing = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/files/nope.txt")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "file_not_found"


def test_yank_channel_and_bundle_endpoints(client) -> None:
    publish(client)
    publish(client, version="1.0.1")
    yank = client.post("/v1/skills/local/pdf-redlines/versions/1.0.1/yank")
    assert yank.status_code == 200
    assert yank.json()["yanked"] is True
    assert client.get("/v1/skills/local/pdf-redlines").json()["latest"] == "1.0.0"
    body = client.get("/v1/skills/local/pdf-redlines/versions/1.0.1/body")
    assert body.status_code == 200
    assert body.headers["x-lyrebird-yanked"] == "true"

    unyank = client.post("/v1/skills/local/pdf-redlines/versions/1.0.1/unyank")
    assert unyank.json()["yanked"] is False

    put = client.put("/v1/skills/local/pdf-redlines/channels/stable", json={"version": "1.0.0"})
    assert put.status_code == 200
    assert put.json()["channel"] == "stable"
    reserved = client.put(
        "/v1/skills/local/pdf-redlines/channels/latest", json={"version": "1.0.0"}
    )
    assert reserved.status_code == 422
    assert reserved.json()["error"]["code"] == "invalid_channel"

    created = client.post("/v1/bundles/local/flock-default")
    assert created.status_code == 201
    assert created.json()["pins"] == []
    duplicate = client.post("/v1/bundles/local/flock-default")
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["code"] == "bundle_exists"

    pinned = client.put(
        "/v1/bundles/local/flock-default/pins/pdf-redlines", json={"version": "stable"}
    )
    assert pinned.status_code == 200
    assert pinned.json()["revision"] == 1
    assert pinned.json()["pins"][0]["version"] == "1.0.0"

    assert client.get("/v1/bundles/local/flock-default").status_code == 200
    bundles = client.get("/v1/bundles").json()["bundles"]
    assert [b["name"] for b in bundles] == ["flock-default"]

    removed = client.delete("/v1/bundles/local/flock-default/pins/pdf-redlines")
    assert removed.status_code == 200
    assert removed.json()["pins"] == []
    assert client.delete("/v1/skills/local/pdf-redlines/channels/stable").json() == {
        "removed": "stable"
    }


def test_resolve_etag_and_errors(client) -> None:
    publish(client)
    first = client.post("/v1/resolve", json={})
    assert first.status_code == 200
    payload = first.json()
    assert first.headers["etag"] == f'"{payload["etag"]}"'
    assert payload["skills"][0]["id"] == "local/pdf-redlines"
    assert payload["bundle"] is None

    not_modified = client.post(
        "/v1/resolve", json={}, headers={"If-None-Match": first.headers["etag"]}
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""
    unquoted = client.post("/v1/resolve", json={}, headers={"If-None-Match": payload["etag"]})
    assert unquoted.status_code == 304

    both = client.post("/v1/resolve", json={"bundle": "b", "selectors": ["local/pdf-redlines"]})
    assert both.status_code == 422
    assert both.json()["error"]["code"] == "invalid_request"

    missing = client.post("/v1/resolve", json={"selectors": ["local/nope"]})
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "skill_not_found"

    bad = client.post("/v1/resolve", json={"selectors": ["nope"]})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_selector"


def test_openapi_available(client) -> None:
    spec = client.get("/openapi.json")
    assert spec.status_code == 200
    paths = spec.json()["paths"]
    assert "/v1/resolve" in paths
    assert "/v1/skills/{tenant}/{name}/versions" in paths


def test_resolve_asset_urls_prompt_and_cache(client) -> None:
    publish(client)
    response = client.post("/v1/resolve", json={})
    payload = response.json()
    assert response.headers["cache-control"] == "no-cache"
    assert payload["base_url"] == "http://testserver"
    entry = payload["skills"][0]
    assert entry["archive_url"] == "/v1/skills/local/pdf-redlines/versions/1.0.0/archive"
    etag = response.headers["etag"]

    prompt = client.post("/v1/resolve?format=prompt", json={})
    assert prompt.status_code == 200
    assert prompt.headers["content-type"].startswith("text/markdown")
    assert prompt.headers["etag"] == etag
    assert prompt.headers["cache-control"] == "no-cache"
    assert prompt.text == (
        "## Available skills\n\n"
        "- pdf-redlines (local/pdf-redlines@1.0.0) — "
        "Handle pdf-redlines tasks. Use when the user asks about pdf-redlines.\n"
    )
    not_modified = client.post(
        "/v1/resolve?format=prompt", json={}, headers={"If-None-Match": etag}
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""

    empty = client.post("/v1/resolve?format=prompt", json={"tenant": "empty"})
    assert empty.status_code == 200
    assert empty.text == "## Available skills\n\n(none)\n"

    bad = client.post("/v1/resolve?format=yaml", json={})
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_request"


def test_asset_cache_headers_and_304(client) -> None:
    files = {
        "SKILL.md": make_skill_md("pdf-redlines"),
        "references/checklist.md": b"# Checklist\n",
    }
    publish(client, files=files)
    manifest = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0").json()
    skill_sha = next(f["sha256"] for f in manifest["files"] if f["path"] == "SKILL.md")
    ref_sha = next(f["sha256"] for f in manifest["files"] if f["path"] == "references/checklist.md")

    body = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/body")
    assert body.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert body.headers["etag"] == f'"{skill_sha}"'
    body_304 = client.get(
        "/v1/skills/local/pdf-redlines/versions/1.0.0/body",
        headers={"If-None-Match": f'"{skill_sha}"'},
    )
    assert body_304.status_code == 304
    assert body_304.content == b""

    ref = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/files/references/checklist.md")
    assert ref.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert ref.headers["etag"] == f'"{ref_sha}"'
    ref_304 = client.get(
        "/v1/skills/local/pdf-redlines/versions/1.0.0/files/references/checklist.md",
        headers={"If-None-Match": ref.headers["etag"]},
    )
    assert ref_304.status_code == 304
    assert ref_304.content == b""

    assert client.get("/v1/skills").headers["cache-control"] == "no-cache"
    assert client.get("/v1/skills/local/pdf-redlines").headers["cache-control"] == "no-cache"


def test_skill_archive_endpoint(client) -> None:
    import io
    import tarfile
    import zipfile

    files = {
        "SKILL.md": make_skill_md("pdf-redlines"),
        "references/checklist.md": b"# Checklist\n",
        "scripts/blob.bin": b"\x00\x01\x02",
    }
    publish(client, files=files)
    manifest = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0").json()

    tar_response = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/archive")
    assert tar_response.status_code == 200
    assert tar_response.headers["content-type"] == "application/gzip"
    assert tar_response.headers["etag"] == f'"{manifest["digest"]}"'
    assert tar_response.headers["cache-control"] == "private, max-age=31536000, immutable"
    assert (
        tar_response.headers["content-disposition"]
        == 'attachment; filename="local-pdf-redlines-1.0.0.tar.gz"'
    )
    with tarfile.open(fileobj=io.BytesIO(tar_response.content), mode="r:gz") as tar:
        tar_files: dict[str, bytes] = {}
        for member in tar.getmembers():
            handle = tar.extractfile(member)
            assert handle is not None
            tar_files[member.name] = handle.read()
    assert tar_files == {
        "pdf-redlines/SKILL.md": files["SKILL.md"],
        "pdf-redlines/references/checklist.md": b"# Checklist\n",
        "pdf-redlines/scripts/blob.bin": b"\x00\x01\x02",
    }
    assert (
        client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/archive").content
        == tar_response.content
    )
    not_modified = client.get(
        "/v1/skills/local/pdf-redlines/versions/1.0.0/archive",
        headers={"If-None-Match": tar_response.headers["etag"]},
    )
    assert not_modified.status_code == 304
    assert not_modified.content == b""

    zip_response = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/archive?format=zip")
    assert zip_response.status_code == 200
    assert zip_response.headers["content-type"] == "application/zip"
    assert (
        zip_response.headers["content-disposition"]
        == 'attachment; filename="local-pdf-redlines-1.0.0.zip"'
    )
    with zipfile.ZipFile(io.BytesIO(zip_response.content)) as archive:
        zip_files = {name: archive.read(name) for name in archive.namelist()}
    assert zip_files == tar_files

    bad = client.get("/v1/skills/local/pdf-redlines/versions/1.0.0/archive?format=rar")
    assert bad.status_code == 422
    assert bad.json()["error"]["code"] == "invalid_request"
    missing = client.get("/v1/skills/local/pdf-redlines/versions/9.9.9/archive")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "version_not_found"


def test_bundle_archive_endpoint(client) -> None:
    import io
    import json
    import tarfile

    publish(client, name="alpha")
    publish(client, name="beta", version="0.9.0")
    client.post("/v1/bundles/local/dev")
    client.put("/v1/bundles/local/dev/pins/alpha", json={"version": "latest"})
    client.put("/v1/bundles/local/dev/pins/beta", json={"version": "0.9.0"})
    resolved = client.post("/v1/resolve", json={"bundle": "dev"})

    archive = client.get("/v1/bundles/local/dev/archive")
    assert archive.status_code == 200
    assert archive.headers["content-type"] == "application/gzip"
    assert archive.headers["cache-control"] == "no-cache"
    assert archive.headers["etag"] == resolved.headers["etag"]
    assert archive.headers["x-lyrebird-bundle-revision"] == "2"
    assert archive.headers["content-disposition"] == 'attachment; filename="local-dev-r2.tar.gz"'
    with tarfile.open(fileobj=io.BytesIO(archive.content), mode="r:gz") as tar:
        entries: dict[str, bytes] = {}
        for member in tar.getmembers():
            handle = tar.extractfile(member)
            assert handle is not None
            entries[member.name] = handle.read()
    assert set(entries) == {"alpha/SKILL.md", "beta/SKILL.md", ".lyrebird.lock.json"}
    lock = json.loads(entries[".lyrebird.lock.json"])
    assert lock["mode"] == "bundle"
    assert lock["bundle"] == {"name": "dev", "revision": 2}
    assert [pin["id"] for pin in lock["pins"]] == ["local/alpha", "local/beta"]
    assert lock["files"] == ["alpha/SKILL.md", "beta/SKILL.md"]
    not_modified = client.get(
        "/v1/bundles/local/dev/archive", headers={"If-None-Match": archive.headers["etag"]}
    )
    assert not_modified.status_code == 304
    zip_archive = client.get("/v1/bundles/local/dev/archive?format=zip")
    assert zip_archive.status_code == 200
    assert zip_archive.headers["content-type"] == "application/zip"
    missing = client.get("/v1/bundles/local/missing/archive")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "bundle_not_found"
