"""Semver parsing and precedence (MAJOR.MINOR.PATCH[-prerelease], no build metadata)."""

from __future__ import annotations

import re

SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)"
    r"(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?$"
)


def is_semver(text: str) -> bool:
    return isinstance(text, str) and SEMVER_RE.fullmatch(text) is not None


def _parse(text: str) -> tuple[int, int, int, str | None]:
    if not isinstance(text, str):
        raise ValueError(f"invalid version: {text!r}")
    match = SEMVER_RE.fullmatch(text)
    if match is None:
        raise ValueError(f"invalid version: {text!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3)), match.group(4)


def prerelease_of(text: str) -> str | None:
    return _parse(text)[3]


def is_stable(text: str) -> bool:
    return prerelease_of(text) is None


def semver_key(text: str) -> tuple[int, int, int, int, tuple[tuple[int, int | str], ...]]:
    """Sort key implementing SemVer precedence; stable sorts above prerelease."""
    major, minor, patch, pre = _parse(text)
    if pre is None:
        return (major, minor, patch, 1, ())
    identifiers: list[tuple[int, int | str]] = []
    for part in pre.split("."):
        if part.isdigit():
            identifiers.append((0, int(part)))
        else:
            identifiers.append((1, part))
    return (major, minor, patch, 0, tuple(identifiers))
