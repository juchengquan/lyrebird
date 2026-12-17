"""Registry semantics: publish, channels, bundles, resolve, content lookup."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .digest import file_entries, sha256_hex, tree_digest, validate_rel_path
from .errors import LyrebirdError
from .semver import is_semver, is_stable, semver_key
from .skillmd import NAME_RE, parse_frontmatter
from .store import Store

DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
MAX_TENANT = 63
MAX_SKILL_NAME = 64
MAX_CHANNEL = 64
MAX_BUNDLE_NAME = 64


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def validate_tenant(tenant: str) -> str:
    if not isinstance(tenant, str) or not NAME_RE.fullmatch(tenant) or len(tenant) > MAX_TENANT:
        raise LyrebirdError(
            "invalid_request",
            f"invalid tenant {tenant!r}: use lowercase letters, digits and single hyphens",
            422,
        )
    return tenant


def validate_skill_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or len(name) > MAX_SKILL_NAME:
        raise LyrebirdError(
            "invalid_request",
            f"invalid skill name {name!r}: use lowercase letters, digits and single hyphens",
            422,
        )
    return name


def validate_channel(channel: str) -> str:
    if (
        not isinstance(channel, str)
        or not NAME_RE.fullmatch(channel)
        or len(channel) > MAX_CHANNEL
        or channel == "latest"
        or is_semver(channel)
    ):
        raise LyrebirdError(
            "invalid_channel",
            f"invalid channel {channel!r}: lowercase slug, not 'latest', not a semver version",
            422,
        )
    return channel


def validate_bundle_name(name: str) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name) or len(name) > MAX_BUNDLE_NAME:
        raise LyrebirdError(
            "invalid_bundle_name",
            f"invalid bundle name {name!r}: use lowercase letters, digits and single hyphens",
            422,
        )
    return name


@dataclass(frozen=True)
class ParsedSelector:
    tenant: str
    name: str
    target: str | None
    digest: str | None


def parse_selector(text: str) -> ParsedSelector:
    if not isinstance(text, str) or not text.strip():
        raise LyrebirdError("invalid_selector", f"invalid selector {text!r}", 422)
    raw = text.strip()
    base, hash_sep, digest = raw.partition("#")
    if hash_sep:
        if DIGEST_RE.fullmatch(digest) is None:
            raise LyrebirdError("invalid_selector", f"invalid digest in selector {text!r}", 422)
    else:
        digest = ""
    tenant, slash, rest = base.partition("/")
    if not slash or "/" in rest or not tenant or not rest:
        raise LyrebirdError(
            "invalid_selector", f"selector {text!r} must be tenant/name[@version|@channel]", 422
        )
    name, at, target = rest.partition("@")
    if at and not target:
        raise LyrebirdError("invalid_selector", f"missing version or channel in {text!r}", 422)
    if (
        NAME_RE.fullmatch(tenant) is None
        or len(tenant) > MAX_TENANT
        or NAME_RE.fullmatch(name) is None
        or len(name) > MAX_SKILL_NAME
    ):
        raise LyrebirdError("invalid_selector", f"invalid tenant or skill name in {text!r}", 422)
    if target:
        valid_target = (
            target == "latest"
            or is_semver(target)
            or (NAME_RE.fullmatch(target) is not None and len(target) <= MAX_CHANNEL)
        )
        if not valid_target:
            raise LyrebirdError(
                "invalid_selector", f"invalid version or channel in selector {text!r}", 422
            )
    return ParsedSelector(
        tenant=tenant,
        name=name,
        target=target or None,
        digest=digest or None,
    )


class LyrebirdService:
    def __init__(self, data_dir: Path, default_tenant: str = "local") -> None:
        self.store = Store(data_dir)
        self.default_tenant = default_tenant

    # ------------------------------------------------------------------ helpers

    def _skill_exists(self, conn: sqlite3.Connection, tenant: str, name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM skills WHERE tenant = ? AND name = ?", (tenant, name)
        ).fetchone()
        return row is not None

    def _require_skill(self, conn: sqlite3.Connection, tenant: str, name: str) -> None:
        if not self._skill_exists(conn, tenant, name):
            raise LyrebirdError(
                "skill_not_found",
                f"skill {tenant}/{name} not found",
                404,
                {"id": f"{tenant}/{name}"},
            )

    def _version_row(
        self, conn: sqlite3.Connection, tenant: str, name: str, version: str
    ) -> sqlite3.Row | None:
        return conn.execute(
            "SELECT * FROM versions WHERE tenant = ? AND skill_name = ? AND version = ?",
            (tenant, name, version),
        ).fetchone()

    def _require_version(
        self, conn: sqlite3.Connection, tenant: str, name: str, version: str
    ) -> sqlite3.Row:
        self._require_skill(conn, tenant, name)
        row = self._version_row(conn, tenant, name, version)
        if row is None:
            raise LyrebirdError(
                "version_not_found",
                f"{tenant}/{name}@{version} not found",
                404,
                {"id": f"{tenant}/{name}", "version": version},
            )
        return row

    def _latest_row(self, conn: sqlite3.Connection, tenant: str, name: str) -> sqlite3.Row | None:
        rows = conn.execute(
            "SELECT * FROM versions WHERE tenant = ? AND skill_name = ? AND yanked = 0",
            (tenant, name),
        ).fetchall()
        stable = [row for row in rows if is_stable(row["version"])]
        if not stable:
            return None
        return max(stable, key=lambda row: semver_key(row["version"]))

    def _manifest(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": f"{row['tenant']}/{row['skill_name']}",
            "tenant": row["tenant"],
            "name": row["skill_name"],
            "version": row["version"],
            "digest": row["digest"],
            "yanked": bool(row["yanked"]),
            "created_at": row["created_at"],
            "frontmatter": json.loads(row["frontmatter_json"]),
            "files": json.loads(row["files_json"]),
        }

    def _index_entry(self, row: sqlite3.Row) -> dict[str, Any]:
        frontmatter = json.loads(row["frontmatter_json"])
        tenant = row["tenant"]
        name = row["skill_name"]
        version = row["version"]
        return {
            "id": f"{tenant}/{name}",
            "tenant": tenant,
            "name": name,
            "version": version,
            "digest": row["digest"],
            "yanked": bool(row["yanked"]),
            "description": frontmatter.get("description", ""),
            "body_url": f"/v1/skills/{tenant}/{name}/versions/{version}/body",
            "manifest_url": f"/v1/skills/{tenant}/{name}/versions/{version}",
            "archive_url": f"/v1/skills/{tenant}/{name}/versions/{version}/archive",
        }

    def _summary(self, conn: sqlite3.Connection, tenant: str, name: str) -> dict[str, Any]:
        rows = conn.execute(
            "SELECT version, frontmatter_json FROM versions WHERE tenant = ? AND skill_name = ?",
            (tenant, name),
        ).fetchall()
        latest_row = self._latest_row(conn, tenant, name)
        latest = latest_row["version"] if latest_row is not None else None
        versions = sorted((row["version"] for row in rows), key=semver_key)
        named = conn.execute(
            "SELECT channel, version FROM channels WHERE tenant = ? AND skill_name = ? "
            "ORDER BY channel",
            (tenant, name),
        ).fetchall()
        channels: dict[str, str | None] = {"latest": latest}
        for row in named:
            channels[row["channel"]] = row["version"]
        if latest_row is not None:
            description = json.loads(latest_row["frontmatter_json"]).get("description", "")
        elif rows:
            top = max(rows, key=lambda row: semver_key(row["version"]))
            description = json.loads(top["frontmatter_json"]).get("description", "")
        else:
            description = ""
        return {
            "id": f"{tenant}/{name}",
            "tenant": tenant,
            "name": name,
            "description": description,
            "channels": channels,
            "latest": latest,
            "versions": versions,
        }

    # ------------------------------------------------------------------ publish / read

    def publish(
        self,
        tenant: str,
        name: str,
        version: str,
        files: list[tuple[str, bytes]],
    ) -> tuple[dict[str, Any], bool]:
        validate_tenant(tenant)
        validate_skill_name(name)
        if not is_semver(version):
            raise LyrebirdError("invalid_version", f"invalid version {version!r}", 422)
        if not files:
            raise LyrebirdError("invalid_skill", "a skill must contain SKILL.md", 422)

        seen: set[str] = set()
        for path, _ in files:
            try:
                validate_rel_path(path)
            except ValueError as exc:
                raise LyrebirdError("invalid_skill", str(exc), 422) from exc
            if path in seen:
                raise LyrebirdError("invalid_skill", f"duplicate file path {path!r}", 422)
            seen.add(path)

        skill_md = next((content for path, content in files if path == "SKILL.md"), None)
        if skill_md is None:
            raise LyrebirdError("invalid_skill", "SKILL.md is required at the skill root", 422)
        try:
            frontmatter = parse_frontmatter(skill_md, expected_name=name)
        except ValueError as exc:
            raise LyrebirdError("invalid_skill", str(exc), 422) from exc

        entries = file_entries(files)
        digest = tree_digest(entries)
        frontmatter_json = json.dumps(frontmatter, sort_keys=True, ensure_ascii=False)
        files_json = json.dumps(entries, sort_keys=True, ensure_ascii=False)

        with self.store.connect() as conn:
            existing = self._version_row(conn, tenant, name, version)
            if existing is not None:
                if existing["digest"] == digest:
                    return self._manifest(existing), False
                raise LyrebirdError(
                    "version_exists",
                    f"{tenant}/{name}@{version} already exists with a different digest",
                    409,
                    {"id": f"{tenant}/{name}", "version": version},
                )
            for _, content in files:
                self.store.put_blob(content)
            created_at = _now()
            conn.execute(
                "INSERT OR IGNORE INTO skills (tenant, name, created_at) VALUES (?, ?, ?)",
                (tenant, name, created_at),
            )
            conn.execute(
                "INSERT INTO versions (tenant, skill_name, version, digest, frontmatter_json, "
                "files_json, yanked, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (tenant, name, version, digest, frontmatter_json, files_json, created_at),
            )
            return {
                "id": f"{tenant}/{name}",
                "tenant": tenant,
                "name": name,
                "version": version,
                "digest": digest,
                "yanked": False,
                "created_at": created_at,
                "frontmatter": frontmatter,
                "files": entries,
            }, True

    def list_skills(self, tenant: str, q: str | None = None) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT name FROM skills WHERE tenant = ? ORDER BY name", (tenant,)
            ).fetchall()
            summaries = [self._summary(conn, tenant, row["name"]) for row in rows]
        if q:
            needle = q.lower()
            summaries = [
                s
                for s in summaries
                if needle in s["id"].lower()
                or needle in s["name"].lower()
                or needle in s["description"].lower()
            ]
        return {"skills": summaries}

    def get_skill_summary(self, tenant: str, name: str) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            self._require_skill(conn, tenant, name)
            return self._summary(conn, tenant, name)

    def get_version(self, tenant: str, name: str, version: str) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            row = self._require_version(conn, tenant, name, version)
            return self._manifest(row)

    def get_body(self, tenant: str, name: str, version: str) -> tuple[bytes, dict[str, Any]]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            row = self._require_version(conn, tenant, name, version)
            manifest = self._manifest(row)
        entry = next((f for f in manifest["files"] if f["path"] == "SKILL.md"), None)
        if entry is None:
            raise LyrebirdError("file_not_found", "SKILL.md missing from manifest", 404)
        content = self.store.get_blob(entry["sha256"])
        info = {
            "file_sha": entry["sha256"],
            "version": manifest["version"],
            "digest": manifest["digest"],
            "yanked": manifest["yanked"],
        }
        return content, info

    def get_file(
        self, tenant: str, name: str, version: str, path: str
    ) -> tuple[bytes, dict[str, Any]]:
        validate_tenant(tenant)
        try:
            validate_rel_path(path)
        except ValueError as exc:
            raise LyrebirdError("file_not_found", str(exc), 404) from exc
        with self.store.connect() as conn:
            row = self._require_version(conn, tenant, name, version)
            files = json.loads(row["files_json"])
        entry = next((f for f in files if f["path"] == path), None)
        if entry is None:
            raise LyrebirdError(
                "file_not_found",
                f"{tenant}/{name}@{version} has no file {path!r}",
                404,
                {"path": path},
            )
        content = self.store.get_blob(entry["sha256"])
        info = {
            "file_sha": entry["sha256"],
            "version": row["version"],
            "digest": row["digest"],
            "yanked": bool(row["yanked"]),
        }
        return content, info

    def _manifest_files(self, row: sqlite3.Row) -> dict[str, bytes]:
        manifest = self._manifest(row)
        files: dict[str, bytes] = {}
        for entry in manifest["files"]:
            content = self.store.get_blob(entry["sha256"])
            if sha256_hex(content) != entry["sha256"]:
                raise LyrebirdError(
                    "digest_mismatch",
                    f"stored content for {manifest['id']}@{manifest['version']}:"
                    f"{entry['path']} does not match its file digest",
                    409,
                )
            files[f"{manifest['name']}/{entry['path']}"] = content
        return files

    def get_skill_archive(
        self, tenant: str, name: str, version: str
    ) -> tuple[dict[str, bytes], dict[str, Any]]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            row = self._require_version(conn, tenant, name, version)
        files = self._manifest_files(row)
        info = {
            "id": f"{row['tenant']}/{row['skill_name']}",
            "version": row["version"],
            "digest": row["digest"],
            "yanked": bool(row["yanked"]),
        }
        return files, info

    def get_bundle_archive(
        self, tenant: str, bundle: str
    ) -> tuple[dict[str, bytes], dict[str, Any]]:
        validate_tenant(tenant)
        resolved = self.resolve(tenant, bundle=bundle)
        files: dict[str, bytes] = {}
        pins: list[dict[str, Any]] = []
        with self.store.connect() as conn:
            for entry in resolved["skills"]:
                row = self._version_row(conn, entry["tenant"], entry["name"], entry["version"])
                if row is None:
                    raise LyrebirdError(
                        "version_not_found",
                        f"{entry['id']}@{entry['version']} no longer exists",
                        404,
                    )
                if row["digest"] != entry["digest"]:
                    raise LyrebirdError(
                        "digest_mismatch",
                        f"digest for {entry['id']}@{entry['version']} does not match resolved pin",
                        409,
                    )
                files.update(self._manifest_files(row))
                pins.append(
                    {"id": entry["id"], "version": entry["version"], "digest": entry["digest"]}
                )
        lock = {
            "lockfile_version": 1,
            "tenant": tenant,
            "mode": "bundle",
            "bundle": resolved["bundle"],
            "pins": pins,
            "files": sorted(files),
        }
        files[".lyrebird.lock.json"] = (
            json.dumps(lock, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        ).encode("utf-8")
        return files, {"bundle": resolved["bundle"], "etag": resolved["etag"]}

    def set_yanked(self, tenant: str, name: str, version: str, yanked: bool) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            row = self._require_version(conn, tenant, name, version)
            if bool(row["yanked"]) != yanked:
                conn.execute(
                    "UPDATE versions SET yanked = ? WHERE tenant = ? AND skill_name = ? "
                    "AND version = ?",
                    (1 if yanked else 0, tenant, name, version),
                )
                row = self._require_version(conn, tenant, name, version)
            return self._manifest(row)

    # ------------------------------------------------------------------ channels

    def set_channel(self, tenant: str, name: str, channel: str, version: str) -> dict[str, Any]:
        validate_tenant(tenant)
        validate_channel(channel)
        if not is_semver(version):
            raise LyrebirdError("invalid_version", f"invalid version {version!r}", 422)
        with self.store.connect() as conn:
            row = self._require_version(conn, tenant, name, version)
            if bool(row["yanked"]):
                raise LyrebirdError(
                    "version_yanked",
                    f"{tenant}/{name}@{version} is yanked; un-yank it before pointing a "
                    "channel at it",
                    409,
                    {"id": f"{tenant}/{name}", "version": version},
                )
            conn.execute(
                "INSERT INTO channels (tenant, skill_name, channel, version) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(tenant, skill_name, channel) DO UPDATE SET version = excluded.version",
                (tenant, name, channel, version),
            )
            return {"channel": channel, "version": version, "digest": row["digest"]}

    def delete_channel(self, tenant: str, name: str, channel: str) -> dict[str, Any]:
        validate_tenant(tenant)
        validate_channel(channel)
        with self.store.connect() as conn:
            self._require_skill(conn, tenant, name)
            cursor = conn.execute(
                "DELETE FROM channels WHERE tenant = ? AND skill_name = ? AND channel = ?",
                (tenant, name, channel),
            )
            if cursor.rowcount == 0:
                raise LyrebirdError(
                    "channel_not_found",
                    f"channel {channel!r} not found on {tenant}/{name}",
                    404,
                    {"channel": channel},
                )
            return {"removed": channel}

    # ------------------------------------------------------------------ bundles

    def _bundle_dict(
        self, conn: sqlite3.Connection, tenant: str, name: str
    ) -> dict[str, Any] | None:
        row = conn.execute(
            "SELECT tenant, name, revision FROM bundles WHERE tenant = ? AND name = ?",
            (tenant, name),
        ).fetchone()
        if row is None:
            return None
        pins = conn.execute(
            "SELECT skill_tenant, skill_name, version, digest FROM bundle_pins "
            "WHERE tenant = ? AND bundle_name = ? ORDER BY skill_name",
            (tenant, name),
        ).fetchall()
        return {
            "tenant": tenant,
            "name": name,
            "revision": int(row["revision"]),
            "pins": [
                {
                    "id": f"{pin['skill_tenant']}/{pin['skill_name']}",
                    "version": pin["version"],
                    "digest": pin["digest"],
                }
                for pin in pins
            ],
        }

    def _require_bundle(self, conn: sqlite3.Connection, tenant: str, name: str) -> dict[str, Any]:
        bundle = self._bundle_dict(conn, tenant, name)
        if bundle is None:
            raise LyrebirdError(
                "bundle_not_found",
                f"bundle {tenant}/{name} not found",
                404,
                {"bundle": f"{tenant}/{name}"},
            )
        return bundle

    def create_bundle(self, tenant: str, name: str) -> dict[str, Any]:
        validate_tenant(tenant)
        validate_bundle_name(name)
        with self.store.connect() as conn:
            if self._bundle_dict(conn, tenant, name) is not None:
                raise LyrebirdError("bundle_exists", f"bundle {tenant}/{name} already exists", 409)
            conn.execute(
                "INSERT INTO bundles (tenant, name, revision, created_at) VALUES (?, ?, 0, ?)",
                (tenant, name, _now()),
            )
            return self._require_bundle(conn, tenant, name)

    def get_bundle(self, tenant: str, name: str) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            return self._require_bundle(conn, tenant, name)

    def list_bundles(self, tenant: str) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            rows = conn.execute(
                "SELECT name FROM bundles WHERE tenant = ? ORDER BY name", (tenant,)
            ).fetchall()
            bundles = [self._require_bundle(conn, tenant, row["name"]) for row in rows]
        return {"bundles": bundles}

    def _target_version_row(
        self, conn: sqlite3.Connection, tenant: str, name: str, target: str
    ) -> sqlite3.Row:
        """Resolve a version-or-channel value for pinning (allows exact yanked pins)."""
        if target == "latest":
            row = self._latest_row(conn, tenant, name)
            if row is None:
                raise LyrebirdError(
                    "version_not_found",
                    f"{tenant}/{name} has no non-yanked stable version",
                    404,
                    {"id": f"{tenant}/{name}"},
                )
            return row
        if is_semver(target):
            return self._require_version(conn, tenant, name, target)
        if NAME_RE.fullmatch(target) is None or len(target) > MAX_CHANNEL:
            raise LyrebirdError("invalid_selector", f"invalid version or channel {target!r}", 422)
        channel_row = conn.execute(
            "SELECT version FROM channels WHERE tenant = ? AND skill_name = ? AND channel = ?",
            (tenant, name, target),
        ).fetchone()
        if channel_row is None:
            raise LyrebirdError(
                "channel_not_found",
                f"channel {target!r} not found on {tenant}/{name}",
                404,
                {"channel": target},
            )
        row = self._require_version(conn, tenant, name, channel_row["version"])
        if bool(row["yanked"]):
            raise LyrebirdError(
                "version_yanked",
                f"channel {target!r} on {tenant}/{name} points to yanked version {row['version']}",
                409,
            )
        return row

    def put_pin(
        self, tenant: str, bundle_name: str, skill_name: str, version: str
    ) -> dict[str, Any]:
        validate_tenant(tenant)
        validate_skill_name(skill_name)
        with self.store.connect() as conn:
            self._require_bundle(conn, tenant, bundle_name)
            self._require_skill(conn, tenant, skill_name)
            row = self._target_version_row(conn, tenant, skill_name, version)
            conn.execute(
                "INSERT INTO bundle_pins (tenant, bundle_name, skill_tenant, skill_name, version, "
                "digest) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(tenant, bundle_name, skill_name) DO UPDATE SET "
                "skill_tenant = excluded.skill_tenant, version = excluded.version, "
                "digest = excluded.digest",
                (tenant, bundle_name, tenant, skill_name, row["version"], row["digest"]),
            )
            conn.execute(
                "UPDATE bundles SET revision = revision + 1 WHERE tenant = ? AND name = ?",
                (tenant, bundle_name),
            )
            return self._require_bundle(conn, tenant, bundle_name)

    def delete_pin(self, tenant: str, bundle_name: str, skill_name: str) -> dict[str, Any]:
        validate_tenant(tenant)
        with self.store.connect() as conn:
            self._require_bundle(conn, tenant, bundle_name)
            cursor = conn.execute(
                "DELETE FROM bundle_pins WHERE tenant = ? AND bundle_name = ? AND skill_name = ?",
                (tenant, bundle_name, skill_name),
            )
            if cursor.rowcount == 0:
                raise LyrebirdError(
                    "pin_not_found",
                    f"no pin for {tenant}/{skill_name} in bundle {tenant}/{bundle_name}",
                    404,
                    {"skill": f"{tenant}/{skill_name}"},
                )
            conn.execute(
                "UPDATE bundles SET revision = revision + 1 WHERE tenant = ? AND name = ?",
                (tenant, bundle_name),
            )
            return self._require_bundle(conn, tenant, bundle_name)

    # ------------------------------------------------------------------ resolve

    def _resolve_selector(self, conn: sqlite3.Connection, parsed: ParsedSelector) -> dict[str, Any]:
        skill_id = f"{parsed.tenant}/{parsed.name}"
        self._require_skill(conn, parsed.tenant, parsed.name)
        target = parsed.target
        if target is None or target == "latest":
            row = self._latest_row(conn, parsed.tenant, parsed.name)
            if row is None:
                raise LyrebirdError(
                    "version_not_found",
                    f"{skill_id} has no non-yanked stable version",
                    404,
                    {"id": skill_id},
                )
        elif is_semver(target):
            row = self._require_version(conn, parsed.tenant, parsed.name, target)
        else:
            channel_row = conn.execute(
                "SELECT version FROM channels WHERE tenant = ? AND skill_name = ? AND channel = ?",
                (parsed.tenant, parsed.name, target),
            ).fetchone()
            if channel_row is None:
                raise LyrebirdError(
                    "channel_not_found",
                    f"channel {target!r} not found on {skill_id}",
                    404,
                    {"id": skill_id, "channel": target},
                )
            row = self._require_version(conn, parsed.tenant, parsed.name, channel_row["version"])
            if bool(row["yanked"]):
                raise LyrebirdError(
                    "version_yanked",
                    f"channel {target!r} on {skill_id} points to yanked version {row['version']}",
                    409,
                    {"id": skill_id, "version": row["version"]},
                )
        if parsed.digest is not None and parsed.digest != row["digest"]:
            raise LyrebirdError(
                "digest_mismatch",
                f"selector digest {parsed.digest} does not match resolved digest {row['digest']}",
                409,
                {"expected": parsed.digest, "actual": row["digest"]},
            )
        return self._index_entry(row)

    def resolve(
        self,
        tenant: str,
        bundle: str | None = None,
        selectors: list[str] | None = None,
    ) -> dict[str, Any]:
        validate_tenant(tenant)
        if bundle is not None and selectors is not None:
            raise LyrebirdError("invalid_request", "pass either bundle or selectors, not both", 422)
        bundle_obj: dict[str, Any] | None = None
        entries: list[dict[str, Any]] = []
        with self.store.connect() as conn:
            if bundle is not None:
                validate_bundle_name(bundle)
                resolved_bundle = self._require_bundle(conn, tenant, bundle)
                bundle_obj = {
                    "name": resolved_bundle["name"],
                    "revision": resolved_bundle["revision"],
                }
                for pin in resolved_bundle["pins"]:
                    row = self._version_row(
                        conn, tenant, pin["id"].split("/", 1)[1], pin["version"]
                    )
                    if row is None:
                        raise LyrebirdError(
                            "version_not_found",
                            f"pinned version {pin['id']}@{pin['version']} no longer exists",
                            404,
                            {"pin": pin},
                        )
                    if row["digest"] != pin["digest"]:
                        raise LyrebirdError(
                            "digest_mismatch",
                            f"pin digest for {pin['id']}@{pin['version']} does not match "
                            "stored content",
                            409,
                            {"pin": pin, "actual": row["digest"]},
                        )
                    entries.append(self._index_entry(row))
            elif selectors is not None:
                if not selectors:
                    raise LyrebirdError("invalid_request", "selectors must not be empty", 422)
                for selector in selectors:
                    parsed = parse_selector(selector)
                    if parsed.tenant != tenant:
                        raise LyrebirdError(
                            "invalid_selector",
                            f"selector {selector!r} belongs to tenant {parsed.tenant!r}, "
                            f"not {tenant!r}",
                            422,
                        )
                    entries.append(self._resolve_selector(conn, parsed))
            else:
                rows = conn.execute(
                    "SELECT name FROM skills WHERE tenant = ? ORDER BY name", (tenant,)
                ).fetchall()
                for row in rows:
                    latest = self._latest_row(conn, tenant, row["name"])
                    if latest is not None:
                        entries.append(self._index_entry(latest))
        canonical = json.dumps(
            {
                "tenant": tenant,
                "bundle": bundle_obj,
                "skills": [
                    {
                        "id": e["id"],
                        "version": e["version"],
                        "digest": e["digest"],
                        "yanked": e["yanked"],
                    }
                    for e in entries
                ],
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        etag = sha256_hex(canonical.encode("utf-8"))
        return {"tenant": tenant, "bundle": bundle_obj, "etag": etag, "skills": entries}
