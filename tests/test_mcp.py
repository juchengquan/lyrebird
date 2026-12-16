from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from lyrebird.client import Client
from conftest import encode_files, make_skill_md, run_live_server


def _stdio_params(url: str) -> StdioServerParameters:
    env = dict(os.environ)
    env["LYREBIRD_URL"] = url
    env["LYREBIRD_TENANT"] = "local"
    env.setdefault("LYREBIRD_CONFIG", "/nonexistent/lyre-test-config.toml")
    return StdioServerParameters(
        command=sys.executable,
        args=["-m", "lyrebird", "mcp"],
        env=env,
    )


def _structured(result) -> dict:
    if getattr(result, "structured_content", None) is not None:
        return result.structured_content
    content = result.content
    assert content, "tool result has no content"
    return json.loads(content[0].text)


def _text(result) -> str:
    parts = []
    for item in getattr(result, "content", []):
        parts.append(getattr(item, "text", ""))
    return "\n".join(parts)


def _publish(url: str) -> None:
    client = Client(url)
    files = {
        "SKILL.md": make_skill_md("pdf-redlines"),
        "references/checklist.md": b"# Checklist\n",
        "scripts/blob.bin": b"\x00\x01\x02",
    }
    client.json(
        "POST",
        "/v1/skills/local/pdf-redlines/versions",
        {"version": "1.0.0", "files": encode_files(files)},
    )


async def _exercise(url: str) -> None:
    params = _stdio_params(url)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert {tool.name for tool in tools.tools} == {
                "resolve_skills",
                "list_skills",
                "load_skill",
                "read_skill_file",
            }

            resolved = await session.call_tool("resolve_skills", {})
            assert not resolved.is_error
            data = _structured(resolved)
            assert data["skills"][0]["id"] == "local/pdf-redlines"

            listing = await session.call_tool("list_skills", {"q": "pdf"})
            assert not listing.is_error
            assert _structured(listing)["skills"][0]["name"] == "pdf-redlines"

            loaded = await session.call_tool("load_skill", {"skill": "local/pdf-redlines"})
            assert not loaded.is_error
            data = _structured(loaded)
            assert data["id"] == "local/pdf-redlines"
            assert data["version"] == "1.0.0"
            assert "Do the thing." in data["body"]
            assert {f["path"] for f in data["files"]} == {
                "SKILL.md",
                "references/checklist.md",
                "scripts/blob.bin",
            }

            text = await session.call_tool(
                "read_skill_file",
                {"skill": "local/pdf-redlines@1.0.0", "path": "references/checklist.md"},
            )
            assert not text.is_error
            data = _structured(text)
            assert data["encoding"] == "utf-8"
            assert data["content"] == "# Checklist\n"

            binary = await session.call_tool(
                "read_skill_file",
                {"skill": "local/pdf-redlines", "path": "scripts/blob.bin"},
            )
            assert not binary.is_error
            data = _structured(binary)
            assert data["encoding"] == "base64"


def test_mcp_tools_over_stdio(live_server: str) -> None:
    _publish(live_server)
    asyncio.run(_exercise(live_server))


async def _unreachable(url: str) -> None:
    params = _stdio_params(url)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("resolve_skills", {})
            assert result.is_error is True
            assert "lyre serve" in _text(result)


def test_mcp_unreachable_daemon_is_tool_error(tmp_path: Path) -> None:
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    asyncio.run(_unreachable(f"http://127.0.0.1:{port}"))
