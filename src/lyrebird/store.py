"""SQLite metadata store and content-addressed blob store."""

from __future__ import annotations

import os
import sqlite3
import uuid
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from .digest import sha256_hex

SCHEMA_VERSION = 1

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS skills (
    tenant TEXT NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant, name)
);
CREATE TABLE IF NOT EXISTS versions (
    tenant TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    version TEXT NOT NULL,
    digest TEXT NOT NULL,
    frontmatter_json TEXT NOT NULL,
    files_json TEXT NOT NULL,
    yanked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant, skill_name, version),
    FOREIGN KEY (tenant, skill_name) REFERENCES skills (tenant, name)
);
CREATE TABLE IF NOT EXISTS channels (
    tenant TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    channel TEXT NOT NULL,
    version TEXT NOT NULL,
    PRIMARY KEY (tenant, skill_name, channel),
    FOREIGN KEY (tenant, skill_name) REFERENCES skills (tenant, name)
);
CREATE TABLE IF NOT EXISTS bundles (
    tenant TEXT NOT NULL,
    name TEXT NOT NULL,
    revision INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (tenant, name)
);
CREATE TABLE IF NOT EXISTS bundle_pins (
    tenant TEXT NOT NULL,
    bundle_name TEXT NOT NULL,
    skill_tenant TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    version TEXT NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (tenant, bundle_name, skill_name),
    FOREIGN KEY (tenant, bundle_name) REFERENCES bundles (tenant, name)
);
"""


class Store:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = Path(data_dir).expanduser()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "lyrebird.db"
        self.blobs_dir = self.data_dir / "blobs" / "sha256"
        self._init_db()

    @contextmanager
    def connect(self) -> Generator[sqlite3.Connection, None, None]:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(SCHEMA_SQL)
            row = conn.execute("SELECT version FROM schema_version").fetchone()
            if row is None:
                conn.execute("INSERT INTO schema_version (version) VALUES (?)", (SCHEMA_VERSION,))
            elif int(row["version"]) != SCHEMA_VERSION:
                raise RuntimeError(
                    f"unsupported database schema version {row['version']} "
                    f"(expected {SCHEMA_VERSION})"
                )

    def blob_path(self, sha: str) -> Path:
        return self.blobs_dir / sha[:2] / sha

    def put_blob(self, content: bytes) -> str:
        sha = sha256_hex(content)
        path = self.blob_path(sha)
        if path.is_file():
            return sha
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{sha}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        tmp.write_bytes(content)
        tmp.replace(path)
        return sha

    def get_blob(self, sha: str) -> bytes:
        return self.blob_path(sha).read_bytes()

    def health(self) -> bool:
        try:
            with self.connect() as conn:
                conn.execute("SELECT 1").fetchone()
            return True
        except sqlite3.Error:
            return False
