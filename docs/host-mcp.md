# Lyrebird Host Guide — MCP Server

`lyre mcp` is a stdio MCP server spawned by an MCP-capable host (Claude Code,
Codex, Claude Desktop, Cursor, …). It is a thin proxy: it reads the same config
as the CLI and forwards to the local Lyrebird daemon over HTTP. It holds no
resolution logic of its own and never opens the database directly.

It is the zero-integration, **live registry** path: no files are synced, and any
MCP host can discover and load skills. The trade-off is that tools are
**pull-based** — the skill index is not injected into the system prompt
automatically; the model calls `resolve_skills` itself. The other paths are
the [HTTP asset API](host-http.md) (hosts with their own prompt builder) and
`lyre pull` / archives (frameworks that read skill directories natively).

## Prerequisites

The daemon must be running and reachable at the configured `server_url`
(default `http://127.0.0.1:8788`). Check with `lyre service status` or
`curl -s http://127.0.0.1:8788/health`.

## Registering the server

Claude Code (user scope, available in all projects):

```bash
claude mcp add --transport stdio --scope user lyre -- \
  /Users/blackmount8/_repository/lyrebird/.venv/bin/lyre mcp
# remove with: claude mcp remove lyre -s user
```

Use an absolute path to the `lyre` executable (for example
`<repo>/.venv/bin/lyre`); `lyre` on PATH also works if installed via
`uv tool install .`.

Generic MCP host configuration:

```json
{"mcpServers": {"lyre": {"command": "/absolute/path/to/lyre", "args": ["mcp"]}}}
```

The server needs no arguments; it reads `~/.config/lyrebird/config.toml` and
`LYREBIRD_URL` / `LYREBIRD_TENANT` like the CLI, so point those at the daemon
if it is not on the default port.

## Tools

All four tools mirror `/v1` endpoints.

| Tool | Input | Returns |
|---|---|---|
| `resolve_skills` | `{bundle?: string, selectors?: string[]}` | the same JSON object as `POST /v1/resolve` (with `skills`, urls, `etag`, `base_url` when applicable) |
| `list_skills` | `{q?: string}` | published skills with channels and current version |
| `load_skill` | `{skill: string, version?: string}` | `{id, tenant, name, version, digest, yanked, description, body, files}` |
| `read_skill_file` | `{skill: string, path: string, version?: string}` | `{skill, version, path, size, encoding, content}` |

Details:

- `skill` is `tenant/name`; selector syntax is also accepted (`local/pdf@stable`).
  `version` defaults to current `latest`. Passing both `@` in `skill` and a
  `version` argument is an error — pass one or the other.
- `resolve_skills` with neither argument resolves every current skill; with
  `bundle` it resolves that bundle; with `selectors` it resolves ad-hoc
  selectors.
- `load_skill` returns the raw `SKILL.md` body plus the manifest file list, so
  the model can discover `references/`, `scripts/`, etc.
- `read_skill_file` takes a path relative to the skill root (for example
  `references/guide.md`). UTF-8 text is returned as text; binary content is
  returned base64-encoded. Files larger than 256 KiB are rejected with
  `file_too_large`.

## Error behaviour

If the daemon is unreachable, every tool call returns an MCP tool error
(`isError: true`) whose message names the URL and hints `lyre serve`, e.g.:

```
daemon_unreachable: Lyrebird daemon not reachable at http://127.0.0.1:8788 — run `lyre serve`
```

It never auto-starts a daemon. Lyrebird API errors (`skill_not_found`,
`invalid_selector`, `file_too_large`, …) are likewise surfaced as tool errors
with `code: message`. Check `lyre service status` and
`~/Library/Logs/lyrebird/lyrebird.log` if the daemon looks down.

## Testing MCP

In an interactive Claude Code session in a trusted project:

- run `/mcp` — `lyre` should show connected with the four tools;
- or ask the model: *"Use the lyre `resolve_skills` tool and list the available skills."*

`claude mcp list` from a non-interactive shell may show
`Not checked (folder not trusted)`; that is the CLI's folder-trust check, not a
server failure.

Direct stdio smoke test (no Claude Code needed), from the repo:

```bash
cd ~/_repository/lyrebird
uv run python - <<'PY'
import asyncio, json
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

async def main():
    params = StdioServerParameters(
        command="/Users/blackmount8/_repository/lyrebird/.venv/bin/lyre",
        args=["mcp"],
    )
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print([t.name for t in (await session.list_tools()).tools])
            result = await session.call_tool("resolve_skills", {})
            print(json.dumps(result.structured_content, indent=2)[:500])

asyncio.run(main())
PY
```

The automated suite also drives `lyre mcp` through the official SDK stdio
client against a temporary daemon (`tests/test_mcp.py`).

## Not in v1

MCP resources / URI templates and "skills as assets over MCP" are deferred for
now; v1 exposes only the four tools above. Skill bodies remain Markdown files
in the registry.

See also: [HTTP host guide](host-http.md) · [Manual](manual.md)
