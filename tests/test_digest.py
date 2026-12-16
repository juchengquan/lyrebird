from __future__ import annotations

import pytest

from lyrebird.digest import file_entries, sha256_hex, tree_digest, validate_rel_path


@pytest.mark.parametrize(
    "path",
    ["SKILL.md", "references/checklist.md", "scripts/run.sh", "assets/a b/c.png", "a"],
)
def test_valid_paths(path: str) -> None:
    assert validate_rel_path(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "",
        "/abs/path.md",
        "../escape.md",
        "a/../b.md",
        "a//b.md",
        "a/./b.md",
        "a/",
        "a\\b.md",
        "a\x00b",
        "x" * 513,
        "a/" + "b" * 256,
    ],
)
def test_invalid_paths(path: str) -> None:
    with pytest.raises(ValueError):
        validate_rel_path(path)


def test_file_entries_sorted_and_hashed() -> None:
    entries = file_entries([("b.txt", b"b"), ("a.txt", b"a")])
    assert [e["path"] for e in entries] == ["a.txt", "b.txt"]
    assert entries[0] == {"path": "a.txt", "size": 1, "sha256": sha256_hex(b"a")}


def test_tree_digest_deterministic_and_sensitive() -> None:
    one = file_entries([("SKILL.md", b"one"), ("a.txt", b"x")])
    two = file_entries([("a.txt", b"x"), ("SKILL.md", b"one")])
    assert tree_digest(one) == tree_digest(two)
    assert tree_digest(one).startswith("sha256:")
    changed = file_entries([("SKILL.md", b"two"), ("a.txt", b"x")])
    assert tree_digest(one) != tree_digest(changed)
