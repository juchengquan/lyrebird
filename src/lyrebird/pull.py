"""`lyre pull`: render a resolved bundle into a filesystem tree with a lockfile."""

from __future__ import annotations

import json
import os
import uuid
from pathlib import Path
from typing import Any

from .client import Client
from .digest import sha256_hex, tree_digest, validate_rel_path
from .errors import LyrebirdError

LOCKFILE_NAME = ".lyrebird.lock.json"


def _within(path: Path, root: Path) -> bool:
    try:
        path.resolve().is_relative_to(root)
        return True
    except OSError:
        return False


def _cleanup_empty_parents(dest: Path, root: Path) -> None:
    parent = dest.parent
    while parent != root and _within(parent, root):
        try:
            parent.rmdir()
        except OSError:
            break
        parent = parent.parent


def pull(
    client: Client,
    *,
    tenant: str,
    bundle: str | None,
    target: Path,
    selectors: list[str] | None = None,
    force: bool = False,
) -> dict[str, Any]:
    if bundle is not None and selectors is not None:
        raise LyrebirdError("invalid_request", "pass a bundle or selectors, not both", status=422)
    if bundle is not None:
        resolved = client.resolve(tenant, bundle=bundle)
    elif selectors is not None:
        resolved = client.resolve(tenant, selectors=selectors)
    else:
        resolved = client.resolve(tenant)
    target = Path(target).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    target_root = target.resolve()

    lock_path = target / LOCKFILE_NAME
    old_files: set[str] = set()
    if lock_path.exists():
        try:
            old_lock = json.loads(lock_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError) as exc:
            raise LyrebirdError(
                "invalid_lockfile",
                f"cannot read existing lockfile {lock_path}: {exc}",
                status=0,
            ) from exc
        raw_files = old_lock.get("files", []) if isinstance(old_lock, dict) else None
        if not isinstance(raw_files, list) or not all(isinstance(p, str) for p in raw_files):
            raise LyrebirdError(
                "invalid_lockfile",
                f"lockfile {lock_path} has an invalid 'files' list",
                status=0,
            )
        old_files = set(raw_files)

    new_files: dict[str, bytes] = {}
    pins: list[dict[str, Any]] = []
    for entry in resolved.get("skills", []):
        manifest = client.json("GET", entry["manifest_url"])
        if manifest.get("digest") != entry["digest"]:
            raise LyrebirdError(
                "digest_mismatch",
                f"manifest digest for {entry['id']}@{entry['version']} does not match resolve",
                status=409,
                details={"expected": entry["digest"], "actual": manifest.get("digest")},
            )
        manifest_files = manifest.get("files", [])
        if tree_digest(manifest_files) != manifest["digest"]:
            raise LyrebirdError(
                "digest_mismatch",
                f"file list for {entry['id']}@{entry['version']} does not match its digest",
                status=409,
            )
        for file_entry in manifest_files:
            rel_file = file_entry["path"]
            try:
                validate_rel_path(rel_file)
            except ValueError as exc:
                raise LyrebirdError("invalid_skill", str(exc), 422) from exc
            content = client.raw(
                "GET",
                client.file_url(entry["tenant"], entry["name"], entry["version"], rel_file),
            )
            if len(content) != file_entry["size"] or sha256_hex(content) != file_entry["sha256"]:
                raise LyrebirdError(
                    "digest_mismatch",
                    f"fetched content for {entry['id']}@{entry['version']}:{rel_file} "
                    "does not match its file digest",
                    status=409,
                )
            rel = f"{entry['name']}/{rel_file}"
            validate_rel_path(rel)
            new_files[rel] = content
        pins.append(
            {
                "id": entry["id"],
                "version": entry["version"],
                "digest": entry["digest"],
            }
        )

    conflicts: list[str] = []
    for rel in sorted(new_files):
        dest = target / rel
        if dest.exists() and rel not in old_files:
            conflicts.append(rel)
    if conflicts and not force:
        shown = ", ".join(conflicts[:10])
        more = f" (+{len(conflicts) - 10} more)" if len(conflicts) > 10 else ""
        raise LyrebirdError(
            "pull_conflict",
            f"refusing to overwrite files not managed by Lyrebird: {shown}{more}; "
            "use --force to overwrite",
            status=0,
            details={"paths": conflicts},
        )

    pruned = 0
    for rel in sorted(old_files - set(new_files)):
        try:
            validate_rel_path(rel)
        except ValueError:
            continue  # never touch paths outside the safe relative shape
        dest = target / rel
        if not _within(dest, target_root):
            continue
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
            pruned += 1
            _cleanup_empty_parents(dest, target_root)

    for rel in sorted(new_files):
        dest = target / rel
        if dest.is_dir() and not dest.is_symlink():
            raise LyrebirdError(
                "pull_conflict",
                f"cannot write file {rel}: a directory already exists there",
                status=0,
            )
        dest.parent.mkdir(parents=True, exist_ok=True)
        temp = dest.with_name(f".{dest.name}.lyrebird-tmp-{os.getpid()}-{uuid.uuid4().hex}")
        temp.write_bytes(new_files[rel])
        temp.replace(dest)

    if bundle is not None:
        mode = "bundle"
    elif selectors is not None:
        mode = "selectors"
    else:
        mode = "all"
    lock = {
        "lockfile_version": 1,
        "tenant": resolved["tenant"],
        "mode": mode,
        "bundle": resolved.get("bundle"),
        "pins": pins,
        "files": sorted(new_files),
    }
    lock_text = json.dumps(lock, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    temp = lock_path.with_name(f".{LOCKFILE_NAME}.tmp-{os.getpid()}-{uuid.uuid4().hex}")
    temp.write_text(lock_text, encoding="utf-8")
    temp.replace(lock_path)

    return {
        "skills": len(pins),
        "files": len(new_files),
        "pruned": pruned,
        "target": str(target),
        "lockfile": str(lock_path),
    }
