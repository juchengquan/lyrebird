"""Renderers from a resolved index to host-specific text."""

from __future__ import annotations

from typing import Any


def render_prompt_catalogue(resolved: dict[str, Any]) -> str:
    """Render resolved skills as a markdown catalogue block for a system prompt."""
    lines = ["## Available skills", ""]
    skills = resolved.get("skills", [])
    if not skills:
        lines.append("(none)")
    else:
        for skill in skills:
            description = " ".join(str(skill.get("description", "")).split())
            lines.append(f"- {skill['name']} ({skill['id']}@{skill['version']}) — {description}")
    return "\n".join(lines) + "\n"
