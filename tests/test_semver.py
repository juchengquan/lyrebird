from __future__ import annotations

import pytest

from lyrebird.semver import is_semver, is_stable, prerelease_of, semver_key


def test_valid_versions() -> None:
    for text in (
        "0.0.0",
        "1.0.0",
        "1.2.3",
        "10.20.30",
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "2.0.0-beta.11",
    ):
        assert is_semver(text), text


def test_invalid_versions() -> None:
    for text in (
        "1",
        "1.0",
        "01.0.0",
        "1.0.0+build",
        "v1.0.0",
        "1.0.0-",
        "1.0.0-01",
        "",
        "latest",
        "1.0.0.0",
    ):
        assert not is_semver(text), text


def test_prerelease_and_stable() -> None:
    assert prerelease_of("1.0.0-beta.1") == "beta.1"
    assert not is_stable("1.0.0-beta.1")
    assert is_stable("1.0.0")


def test_precedence_order() -> None:
    ordered = [
        "1.0.0-alpha",
        "1.0.0-alpha.1",
        "1.0.0-alpha.beta",
        "1.0.0-beta",
        "1.0.0-beta.2",
        "1.0.0-beta.11",
        "1.0.0-rc.1",
        "1.0.0",
        "1.0.1",
        "1.1.0",
        "2.0.0",
    ]
    shuffled = list(reversed(ordered))
    assert sorted(shuffled, key=semver_key) == ordered


def test_invalid_version_raises() -> None:
    with pytest.raises(ValueError):
        semver_key("nope")
