# Lyrebird

A local skills registry and runtime resolution service for **Agent Skills**
(`SKILL.md`). One registry, one canonical format, served as an index that hosts
put in a prompt and a body they fetch only when a skill is engaged.

**Status:** M0 (local loop), M1 (MCP + launchd), and API-first asset delivery
built. Start with the [User Manual](docs/manual.md) for workflows, reference,
and troubleshooting. Deeper docs: the design charter at
[`docs/design/2026-12-17-lyrebird.md`](docs/design/2026-12-17-lyrebird.md) and
the HTTP contract at
[`docs/design/2026-12-17-http-contract.md`](docs/design/2026-12-17-http-contract.md).

## Quickstart

```bash
cd ~/_repository/lyrebird
uv sync

# terminal 1 — the local daemon (127.0.0.1:8788)
uv run lyre serve

# terminal 2
uv run lyre publish ./my-skill --version 1.0.0
uv run lyre list
uv run lyre resolve --all
uv run lyre pull --all --into ~/.claude/skills
```

A skill is a directory containing `SKILL.md` (Agent Skills frontmatter: required
`name` + `description`; optional `license`, `compatibility`, `metadata`,
`allowed-tools`) plus optional resources under `references/`, `scripts/`,
`assets/`, etc. The skill name is the frontmatter `name`, published under the
default tenant `local` as `local/<name>`.

`lyre serve` runs in the foreground. Interactive API docs are at
`http://127.0.0.1:8788/docs` (OpenAPI at `/openapi.json`), health at `/health`.

## Configuration

Optional `~/.config/lyrebird/config.toml`:

```toml
server_url = "http://127.0.0.1:8788"  # what clients (CLI, MCP) call
tenant = "local"                      # default tenant
host = "127.0.0.1"                    # what `lyre serve` binds
port = 8788
data_dir = "~/.local/share/lyrebird"  # SQLite db + content-addressed blobs
```

Environment overrides: `LYREBIRD_URL`, `LYREBIRD_TENANT`, `LYREBIRD_HOST`,
`LYREBIRD_PORT`, `LYREBIRD_DATA_DIR`, `LYREBIRD_CONFIG`. Global CLI flags:
`--url`, `--tenant`, `--config`.

- **Data:** `~/.local/share/lyrebird/lyrebird.db` (SQLite, WAL) and
  `blobs/sha256/...` (content-addressed files).
- **Security:** v1 has no auth. `lyre serve` binds loopback only and refuses a
  non-loopback host unless `--unsafe-no-auth` is passed explicitly (it warns
  loudly). Skills' scripts are stored and served but never executed by Lyrebird.

## Commands

All commands except `serve`/`mcp`/`service` talk to the daemon over HTTP.

| Command | What it does |
|---|---|
| `lyre serve [--host H] [--port P] [--data-dir D]` | run the local daemon in the foreground |
| `lyre publish <dir> --version X [--tenant T]` | publish a skill directory as an immutable version |
| `lyre list [--q Q]` | list / search skills |
| `lyre show <skill> [--version X]` | skill summary, or a version manifest |
| `lyre channel set <skill> <channel> <version>` / `remove <skill> <channel>` | mutable named channel pointers (`latest` is computed) |
| `lyre yank <skill>@<version>` / `unyank <skill>@<version>` | hide a version from channels/`latest`; exact pins still resolve |
| `lyre bundle create <name>` / `list` / `show <name>` | named sets of exact pins |
| `lyre bundle add <bundle> <skill[@version\|@channel]>` / `remove <bundle> <skill>` | add/replace or remove a pin (bumps bundle revision) |
| `lyre resolve --all` / `--bundle <name>` / `<selectors…>` | return the resolved index (concrete versions + digests) |
| `lyre pull <bundle\|--all\|--selector S…> --into <dir> [--force]` | render resolved skills into a directory with `.lyrebird.lock.json` (`--selector` repeatable; lockfile `mode: selectors`) |
| `lyre mcp` | stdio MCP server (spawned by an MCP host) |
| `lyre service install\|uninstall\|status` | manage the launchd agent `local.lyrebird` |

`<skill>` is `tenant/name` (or just `name` for the default tenant). A selector
is `tenant/name[@version|@channel][#sha256:<digest>]`.

### Versioning in one paragraph

Versions are immutable and content-addressed by a canonical file-tree digest.
Publishing the same semver with identical bytes is an idempotent no-op;
different bytes is `409 version_exists`. `latest` is computed as the highest
non-yanked stable semver (prereleases never become `latest`). Named channels
(`stable`, …) are explicit pointers set with `lyre channel set` and may not
point at yanked versions. Yanked versions are skipped by channel/`latest`
resolution but exact pins still resolve (flagged `yanked: true`) and their bytes
stay fetchable.

### Pulling into a directory

`lyre pull` resolves the bundle, the selected skills (`--selector`), or all
current skills, fetches each version, checks per-file and tree digests, and
writes `<into>/<skill-name>/…` plus `<into>/.lyrebird.lock.json` recording the
mode/bundle revision, pins and every file it wrote.

```bash
uv run lyre pull --selector local/pdf@1.0.0 --selector local/code-review@stable --into ./skills
```

- Re-pull updates files and prunes only files listed in the previous lockfile
  (empty directories are cleaned).
- It refuses to overwrite files it did not create unless `--force` is given.
- `--into` has no magic default; pass the directory the host reads (for example
  `--into ~/.claude/skills`).

## Connect a host

Guides: [HTTP asset API](docs/host-http.md) · [MCP server](docs/host-mcp.md) ·
[User manual](docs/manual.md).

**MCP (stdio)** — for MCP-capable hosts (Codex, Claude Desktop, Cursor, etc.),
register `lyre mcp` as an MCP server. It reads the same config as the CLI and
proxies to the local daemon:

```bash
# Claude Code
claude mcp add --transport stdio lyre -- /absolute/path/to/lyre mcp

# generic MCP host config
{"mcpServers": {"lyre": {"command": "/absolute/path/to/lyre", "args": ["mcp"]}}}
```

To get a stable `lyre` path, run `uv tool install .` from this repo (or use
`<repo>/.venv/bin/lyre`). The server exposes four tools: `resolve_skills`,
`list_skills`, `load_skill`, `read_skill_file`. The model pulls the index and
then fetches bodies on demand; nothing is injected into the system prompt.
If the daemon is not reachable, a tool call returns an MCP error naming the URL
and hinting `lyre serve`.

**HTTP API** — hosts with their own prompt builder call `POST /v1/resolve`
(returns the index: `id`, `version`, `digest`, `name`, `description`, URLs),
then `GET …/versions/{version}/body` for the engaged skill. Full contract:
[`docs/design/2026-12-17-http-contract.md`](docs/design/2026-12-17-http-contract.md).

**Filesystem** — hosts that read `SKILL.md` directories natively use
`lyre pull --into <dir>`, or fetch a deterministic archive directly:

```bash
curl -fsS http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/archive | tar -xz -C ./skills
curl -fsS "http://127.0.0.1:8788/v1/bundles/local/dev-skills/archive?format=zip" -o dev-skills.zip
```

**Asset URLs (API-first, no MCP)** — every skill is fetchable as raw assets:

```bash
# index as JSON (relative body_url / manifest_url / archive_url + base_url)
curl -s -X POST http://127.0.0.1:8788/v1/resolve -H 'content-type: application/json' -d '{}'
# index as a ready-to-inject prompt block
curl -s -X POST 'http://127.0.0.1:8788/v1/resolve?format=prompt' -H 'content-type: application/json' -d '{}'
# raw SKILL.md and resource files
curl -s http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/body
curl -s http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/files/references/checklist.md
```

- Skill archive: `GET /v1/skills/{tenant}/{name}/versions/{version}/archive?format=tar.gz|zip`
  (layout `<skill-name>/…`, deterministic).
- Bundle archive: `GET /v1/bundles/{tenant}/{name}/archive?format=tar.gz|zip`
  (skill directories + `.lyrebird.lock.json` at root, current bundle revision).
- Versioned assets (`body`, `files`, skill archive) carry
  `Cache-Control: private, max-age=31536000, immutable` + `ETag` and support
  `If-None-Match` → `304`; mutable responses (`resolve`, list, summary, bundle
  archive) use `Cache-Control: no-cache`.

## Always-on daemon (macOS launchd)

```bash
uv run lyre service install    # writes ~/Library/LaunchAgents/local.lyrebird.plist, bootstraps it
uv run lyre service status     # plist present? launchd loaded? daemon healthy?
uv run lyre service uninstall  # boots it out and removes the plist
```

The plist runs `[<the python that ran install>, "-m", "lyrebird", "serve"]`
with `RunAtLoad`, `KeepAlive`, `ProcessType Interactive`, logs to
`~/Library/Logs/lyrebird/lyrebird.log`, and a PATH that includes
`/opt/homebrew/bin` and `~/.local/bin`.

## Development

```bash
uv sync
uv run pytest
```

- Python floor is `>=3.12` (code stays 3.12-compatible); local dev uses 3.14 via
  `.python-version`.
- Layout: `src/lyrebird/` (`api.py`, `service.py`, `store.py`, `skillmd.py`,
  `digest.py`, `semver.py`, `archive.py`, `render.py`, `client.py`, `pull.py`,
  `mcp_server.py`, `launchd.py`, `cli.py`); tests in `tests/`.
- Dependencies: FastAPI, uvicorn, pydantic v2, PyYAML, `mcp>=2.3,<3` (official
  SDK `MCPServer`), plus stdlib `sqlite3`/`tomllib`.
- Cross-framework asset smoke (needs Kingfisher's venv with deepagents):
  `uv run python scripts/cross_framework_smoke.py --bundle dev-skills` fetches
  archive assets over HTTP and verifies Kingfisher's deepagents skill registry
  loads them. See [docs/manual.md](docs/manual.md).
- Known name note: PyPI/npm `lyrebird`, `lyre`, `lyrebird-cli` are taken;
  publication names will be chosen if/when the project is released.
