"""`lyre mcp`: stdio MCP server proxying to the local Lyrebird daemon over HTTP."""

from __future__ import annotations

import base64
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from . import __version__
from .client import Client
from .errors import LyrebirdError

MAX_FILE_BYTES = 256 * 1024


def _selector_for(skill: str, version: str | None) -> str:
    if version is not None:
        if "@" in skill or "#" in skill:
            raise LyrebirdError(
                "invalid_selector",
                "pass either version or a skill selector with @, not both",
                422,
            )
        return f"{skill}@{version}"
    return skill


def build_server(client: Client, tenant: str) -> MCPServer:
    server = MCPServer(
        "lyre",
        version=__version__,
        instructions=(
            "Lyrebird is a skills registry. Call resolve_skills to see which skills are "
            "available (index lines), load_skill to fetch a skill's instructions when it is "
            "relevant, and read_skill_file for its references/scripts."
        ),
    )

    @server.tool(
        name="resolve_skills",
        description=(
            "Return the skill index for a bundle, ad-hoc selectors, or every current "
            "skill when neither is given. Mirrors POST /v1/resolve."
        ),
    )
    def resolve_skills(
        bundle: str | None = None, selectors: list[str] | None = None
    ) -> dict[str, Any]:
        try:
            return client.resolve(tenant, bundle=bundle, selectors=selectors)
        except LyrebirdError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="list_skills",
        description="List/search published skills with their channels and current version.",
    )
    def list_skills(q: str | None = None) -> dict[str, Any]:
        try:
            return client.list_skills(tenant, q=q)
        except LyrebirdError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    @server.tool(
        name="load_skill",
        description=(
            "Load a skill's SKILL.md body and file list. `skill` is tenant/name (selector "
            "syntax like @stable is accepted); `version` defaults to current latest."
        ),
    )
    def load_skill(skill: str, version: str | None = None) -> dict[str, Any]:
        try:
            return _load_skill(skill, version)
        except LyrebirdError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    def _load_skill(skill: str, version: str | None) -> dict[str, Any]:
        selector = _selector_for(skill, version)
        resolved = client.resolve(tenant, selectors=[selector])
        entries = resolved.get("skills", [])
        if not entries:
            raise LyrebirdError("skill_not_found", f"no skill resolved for {selector!r}", 404)
        entry = entries[0]
        manifest = client.json("GET", entry["manifest_url"])
        body_bytes = client.raw("GET", entry["body_url"])
        try:
            body = body_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise LyrebirdError("invalid_skill", "SKILL.md is not valid UTF-8", 422) from exc
        return {
            "id": entry["id"],
            "tenant": entry["tenant"],
            "name": entry["name"],
            "version": entry["version"],
            "digest": entry["digest"],
            "yanked": entry["yanked"],
            "description": entry["description"],
            "body": body,
            "files": manifest["files"],
        }

    @server.tool(
        name="read_skill_file",
        description=(
            "Read a resource file from a skill (path relative to the skill root, e.g. "
            "references/guide.md). Text is returned as utf-8, binary as base64."
        ),
    )
    def read_skill_file(
        skill: str, path: str, version: str | None = None
    ) -> dict[str, Any]:
        try:
            return _read_skill_file(skill, path, version)
        except LyrebirdError as exc:
            raise ToolError(f"{exc.code}: {exc.message}") from exc

    def _read_skill_file(skill: str, path: str, version: str | None) -> dict[str, Any]:
        selector = _selector_for(skill, version)
        resolved = client.resolve(tenant, selectors=[selector])
        entries = resolved.get("skills", [])
        if not entries:
            raise LyrebirdError("skill_not_found", f"no skill resolved for {selector!r}", 404)
        entry = entries[0]
        content = client.raw(
            "GET",
            client.file_url(entry["tenant"], entry["name"], entry["version"], path),
        )
        if len(content) > MAX_FILE_BYTES:
            raise LyrebirdError(
                "file_too_large",
                f"{path!r} is {len(content)} bytes, over the {MAX_FILE_BYTES}-byte tool cap",
                413,
            )
        result: dict[str, Any] = {
            "skill": entry["id"],
            "version": entry["version"],
            "path": path,
            "size": len(content),
        }
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError:
            result["encoding"] = "base64"
            result["content"] = base64.b64encode(content).decode("ascii")
        else:
            if "\x00" in text:
                result["encoding"] = "base64"
                result["content"] = base64.b64encode(content).decode("ascii")
            else:
                result["encoding"] = "utf-8"
                result["content"] = text
        return result

    return server


def run_mcp_server(url: str, tenant: str) -> None:
    build_server(Client(url), tenant).run(transport="stdio")
