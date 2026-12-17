"""Content addressing: safe relative paths, file hashes, canonical tree digest."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from typing import Any


def validate_rel_path(path: str) -> str:
    """Validate a skill-relative POSIX path, returning it unchanged or raising ValueError."""
    if not isinstance(path, str) or not path:
        raise ValueError("path must be a non-empty string")
    if len(path) > 512:
        raise ValueError(f"path too long: {path!r}")
    if "\x00" in path or any(ord(ch) < 32 or ord(ch) == 127 for ch in path):
        raise ValueError(f"path contains control characters: {path!r}")
    if "\\" in path:
        raise ValueError(f"path must use forward slashes: {path!r}")
    if path.startswith("/") or path.endswith("/"):
        raise ValueError(f"path must be relative with no leading/trailing slash: {path!r}")
    for part in path.split("/"):
        if part in ("", ".", ".."):
            raise ValueError(f"invalid path segment in {path!r}")
        if len(part) > 255:
            raise ValueError(f"path segment too long in {path!r}")
    return path


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def file_entries(files: Iterable[tuple[str, bytes]]) -> list[dict[str, Any]]:
    """Sorted manifest entries [{"path", "size", "sha256"}, ...]."""
    entries = [
        {"path": path, "size": len(content), "sha256": sha256_hex(content)}
        for path, content in files
    ]
    entries.sort(key=lambda entry: entry["path"])
    return entries


def tree_digest(entries: Iterable[dict[str, Any]]) -> str:
    """SHA-256 over the canonical sorted [{"path","sha256","size"}] JSON list."""
    manifest = [
        {"path": e["path"], "sha256": e["sha256"], "size": e["size"]}
        for e in sorted(entries, key=lambda e: e["path"])
    ]
    canonical = json.dumps(manifest, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
    return "sha256:" + sha256_hex(canonical.encode("utf-8"))
