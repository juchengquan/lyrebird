"""Parse and strictly validate SKILL.md against the Agent Skills specification."""

from __future__ import annotations

import re
from typing import Any

import yaml

NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ALLOWED_FIELDS = {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
MAX_NAME = 64
MAX_DESCRIPTION = 1024
MAX_COMPATIBILITY = 500


def validate_slug(value: str, what: str = "name") -> str:
    if not isinstance(value, str) or not NAME_RE.fullmatch(value):
        raise ValueError(f"{what} must be lowercase letters, digits and single hyphens")
    if len(value) > MAX_NAME:
        raise ValueError(f"{what} must be at most {MAX_NAME} characters")
    return value


def parse_frontmatter(data: bytes, expected_name: str | None = None) -> dict[str, Any]:
    """Parse SKILL.md bytes; return validated frontmatter or raise ValueError."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValueError("SKILL.md must be valid UTF-8") from exc

    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("SKILL.md must start with YAML frontmatter delimited by ---")
    close = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            close = index
            break
    if close is None:
        raise ValueError("SKILL.md frontmatter is not closed with ---")
    raw_yaml = "\n".join(lines[1:close])
    try:
        parsed = yaml.safe_load(raw_yaml)
    except yaml.YAMLError as exc:
        raise ValueError(f"SKILL.md frontmatter is not valid YAML: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("SKILL.md frontmatter must be a YAML mapping")

    unknown = sorted(set(parsed) - ALLOWED_FIELDS)
    if unknown:
        raise ValueError(f"unknown frontmatter fields: {', '.join(str(k) for k in unknown)}")

    name = parsed.get("name")
    if not isinstance(name, str):
        raise ValueError("frontmatter 'name' is required and must be a string")
    validate_slug(name, "name")
    if expected_name is not None and name != expected_name:
        raise ValueError(f"frontmatter name {name!r} does not match skill name {expected_name!r}")

    description = parsed.get("description")
    if not isinstance(description, str):
        raise ValueError("frontmatter 'description' is required and must be a string")
    if not description.strip():
        raise ValueError("frontmatter 'description' must not be empty")
    if len(description) > MAX_DESCRIPTION:
        raise ValueError(f"frontmatter 'description' must be at most {MAX_DESCRIPTION} characters")

    out: dict[str, Any] = {"name": name, "description": description}

    if "license" in parsed:
        license_value = parsed["license"]
        if not isinstance(license_value, str) or not license_value.strip():
            raise ValueError("frontmatter 'license' must be a non-empty string")
        out["license"] = license_value

    if "compatibility" in parsed:
        compatibility = parsed["compatibility"]
        if not isinstance(compatibility, str):
            raise ValueError("frontmatter 'compatibility' must be a string")
        if len(compatibility) > MAX_COMPATIBILITY:
            raise ValueError(
                f"frontmatter 'compatibility' must be at most {MAX_COMPATIBILITY} characters"
            )
        out["compatibility"] = compatibility

    if "metadata" in parsed:
        metadata = parsed["metadata"]
        if not isinstance(metadata, dict):
            raise ValueError("frontmatter 'metadata' must be a mapping of strings to strings")
        cleaned: dict[str, str] = {}
        for key, value in metadata.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise ValueError("frontmatter 'metadata' keys and values must be strings")
            cleaned[key] = value
        out["metadata"] = cleaned

    if "allowed-tools" in parsed:
        allowed_tools = parsed["allowed-tools"]
        if not isinstance(allowed_tools, str):
            raise ValueError("frontmatter 'allowed-tools' must be a string")
        out["allowed-tools"] = allowed_tools

    return out
