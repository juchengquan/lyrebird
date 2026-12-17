from __future__ import annotations

import pytest
from conftest import make_skill_md

from lyrebird.skillmd import parse_frontmatter


def test_minimal_valid() -> None:
    fm = parse_frontmatter(make_skill_md("pdf-redlines"))
    assert fm["name"] == "pdf-redlines"
    assert (
        fm["description"] == "Handle pdf-redlines tasks. Use when the user asks about pdf-redlines."
    )
    assert set(fm) == {"name", "description"}


def test_optional_fields() -> None:
    raw = make_skill_md(
        "pdf-redlines",
        extra=(
            "license: Apache-2.0\n"
            "compatibility: Requires git and python\n"
            "metadata:\n"
            "  author: example-org\n"
            "  version: '1.0'\n"
            "allowed-tools: Bash(git:*) Read\n"
        ),
    )
    fm = parse_frontmatter(raw, expected_name="pdf-redlines")
    assert fm["license"] == "Apache-2.0"
    assert fm["compatibility"] == "Requires git and python"
    assert fm["metadata"] == {"author": "example-org", "version": "1.0"}
    assert fm["allowed-tools"] == "Bash(git:*) Read"


@pytest.mark.parametrize(
    "name",
    ["PDF-Processing", "-pdf", "pdf-", "pdf--processing", "pdf_processing", "a" * 65, ""],
)
def test_invalid_names(name: str) -> None:
    raw = f"---\nname: '{name}'\ndescription: ok\n---\n".encode()
    with pytest.raises(ValueError):
        parse_frontmatter(raw)


def test_name_must_match_expected() -> None:
    with pytest.raises(ValueError, match="does not match"):
        parse_frontmatter(make_skill_md("pdf-redlines"), expected_name="other")


def test_missing_frontmatter_and_unclosed() -> None:
    with pytest.raises(ValueError, match="must start"):
        parse_frontmatter(b"# Just markdown\n")
    with pytest.raises(ValueError, match="not closed"):
        parse_frontmatter(b"---\nname: a\ndescription: b\n")


@pytest.mark.parametrize(
    "body, message",
    [
        ("---\nname: ok\n---\n", "description"),
        ("---\ndescription: ok\n---\n", "name"),
        ("---\nname: ok\ndescription: ''\n---\n", "description"),
        ("---\nname: ok\ndescription: ok\nunknown: x\n---\n", "unknown"),
        ("---\nname: ok\ndescription: ok\nmetadata:\n  n: 1\n---\n", "metadata"),
        (
            "---\nname: ok\ndescription: ok\ncompatibility: " + "x" * 501 + "\n---\n",
            "compatibility",
        ),
        ("---\nname: ok\ndescription: " + "x" * 1025 + "\n---\n", "description"),
        ("---\nname: ok\ndescription: ok\nlicense: 3\n---\n", "license"),
    ],
)
def test_invalid_frontmatter(body: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        parse_frontmatter(body.encode())


def test_invalid_utf8_and_yaml() -> None:
    with pytest.raises(ValueError, match="UTF-8"):
        parse_frontmatter(b"\xff\xfe")
    with pytest.raises(ValueError, match="YAML"):
        parse_frontmatter(b"---\nname: [unclosed\n---\n")
