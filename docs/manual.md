# Lyrebird Manual

Lyrebird is a local skills registry and runtime resolution service for
**Agent Skills** (`SKILL.md`). You publish skills into it, pin the ones you want
into bundles, and fetch them as assets or resolved indexes into whatever agent
framework you use.

This manual is the operator's guide. For the exact wire contract see
[`2026-12-17-http-contract.md`](design/2026-12-17-http-contract.md); for why
things are the way they are see
[`2026-12-17-lyrebird.md`](design/2026-12-17-lyrebird.md).

## Contents

1. [Mental model](#1-mental-model)
2. [How it runs on this machine](#2-how-it-runs-on-this-machine)
3. [Install, run, and configure](#3-install-run-and-configure)
4. [Authoring skills](#4-authoring-skills)
5. [Publish, update, and retire](#5-publish-update-and-retire)
6. [Bundles and channels](#6-bundles-and-channels)
7. [Pulling skills into a directory](#7-pulling-skills-into-a-directory)
8. [Consuming skills from a host](#8-consuming-skills-from-a-host)
9. [CLI reference](#9-cli-reference)
10. [HTTP API quick reference](#10-http-api-quick-reference)
11. [Configuration reference](#11-configuration-reference)
12. [Operations and security](#12-operations-and-security)
13. [Troubleshooting](#13-troubleshooting)
14. [Development and checks](#14-development-and-checks)

---

## 1. Mental model

Three verbs:

- **Publish** — a skill directory becomes an immutable version, identified by
  `tenant/name@version`, with a server-computed content digest.
- **Resolve** — for a bundle, selectors, or "everything current", Lyrebird
  returns a concrete **index**: each skill's id, version, digest, name and
  description, plus URLs to fetch its body, manifest and archive. Nothing is
  floating: even channel selectors resolve to a concrete version.
- **Render / fetch** — the same canonical files are served as raw HTTP assets
  (body, individual files), as deterministic archives (`tar.gz` / `zip`), or
  materialized into a directory by `lyre pull`.

Progressive disclosure is the central idea: the **index** (name + description)
is small enough to put in a system prompt; the **body** (`SKILL.md`) is fetched
only when a skill is engaged; resources (`references/`, `scripts/`, `assets/`)
are fetched only when needed.

Key terms:

| Term | Meaning |
|---|---|
| **Tenant** | Isolation boundary. v1 is local single-user with default tenant `local`. |
| **Skill** | `tenant/name`. Name comes from `SKILL.md` frontmatter and is immutable. |
| **Version** | Publisher-supplied semver (`MAJOR.MINOR.PATCH[-prerelease]`). Immutable. |
| **Digest** | `sha256:…` over the canonical sorted file manifest. Same bytes → same digest. |
| **`latest`** | Computed: highest non-yanked **stable** semver. Prereleases never become latest. |
| **Channel** | Named mutable pointer (`stable`, `beta`, …) set explicitly; never `latest`, never a semver string. |
| **Yank** | Hides a version from `latest` and channels. Exact pins still resolve and fetch. |
| **Bundle** | Named, tenant-scoped set of exact pins with a bumping `revision` counter. |
| **Selector** | `tenant/name[@version\|@channel][#sha256:<digest>]`; no `@` means `latest`. |
| **Lockfile** | `.lyrebird.lock.json` written by `lyre pull` into the target directory. |

## 2. How it runs on this machine

- **Daemon**: launchd agent `local.lyrebird`, listening on
  `http://127.0.0.1:8788` (loopback only). Started at login, restarted on exit.
- **Plist**: `~/Library/LaunchAgents/local.lyrebird.plist`
- **Logs**: `~/Library/Logs/lyrebird/lyrebird.log`
- **Data**: `~/.local/share/lyrebird/`
  - `lyrebird.db` — SQLite (WAL): skills, versions, channels, bundles, pins.
  - `blobs/sha256/…` — content-addressed skill files.
- **Config**: `~/.config/lyrebird/config.toml` (optional; defaults are fine).
- **Executable**: `<repo>/.venv/bin/lyre` or `uv run lyre` from the repo.
- **Web docs**: `http://127.0.0.1:8788/docs` (Swagger UI) and `/openapi.json`.

> Port note: the default is **8788** because the local Hermes web service already
> listens on 8787. Change it in config if you prefer another port.

## 3. Install, run, and configure

From the repo (`~/_repository/lyrebird`):

```bash
uv sync                    # create .venv and install dependencies
uv run lyre serve          # foreground daemon (development / manual use)
```

Foreground use is fine. To run always-on at login:

```bash
uv run lyre service install
uv run lyre service status
uv run lyre service uninstall
```

`service status` reports three lines: whether the plist is present, whether
launchd has it loaded, and the daemon's `/health` (it also detects a foreign
service answering on the port).

Optional config (`~/.config/lyrebird/config.toml`):

```toml
server_url = "http://127.0.0.1:8788"  # what clients (CLI, MCP) call
tenant = "local"                      # default tenant
host = "127.0.0.1"                    # what `lyre serve` binds
port = 8788
data_dir = "~/.local/share/lyrebird"
```

Environment variables (`LYREBIRD_URL`, `LYREBIRD_TENANT`, `LYREBIRD_HOST`,
`LYREBIRD_PORT`, `LYREBIRD_DATA_DIR`, `LYREBIRD_CONFIG`) override the config
file; CLI flags override both. Put `--url`, `--tenant`, `--config` **before**
the command: `lyre --url http://127.0.0.1:8788 list` (subcommands also accept
`--tenant` after the command).

`lyre serve` refuses a non-loopback `--host` unless you also pass
`--unsafe-no-auth` (there is no authentication in v1). Prefer `tailscale serve`
in front of loopback for remote access.

## 4. Authoring skills

A skill is a directory with `SKILL.md` plus any optional resource files:

```
pdf-redlines/
├── SKILL.md
├── references/checklist.md
├── scripts/count.py
└── assets/template.docx
```

`SKILL.md` starts with YAML frontmatter delimited by `---` lines:

```markdown
---
name: pdf-redlines
description: Produce a redlined PDF review. Use when the user asks to mark up or review a PDF.
---

# PDF redlines

1. Inspect the PDF.
2. ...
```

**Frontmatter rules (Agent Skills spec, validated strictly):**

| Field | Required | Rules |
|---|---|---|
| `name` | yes | ≤64 chars; lowercase letters, digits, single hyphens; must match the skill name you publish under. |
| `description` | yes | 1–1024 chars; non-empty; should say what it does **and when to use it** (there is no `when_to_use` field). |
| `license` | no | non-empty string |
| `compatibility` | no | ≤500 chars |
| `metadata` | no | mapping of string → string |
| `allowed-tools` | no | string (experimental in the spec) |

Unknown frontmatter fields are rejected (`422 invalid_skill`). File path rules:
relative POSIX paths only, no leading `/`, no `..`, no backslashes, no control
characters, no symlinks, no duplicate paths, and `SKILL.md` must be at the root.

Versions are **not** stored in `SKILL.md`; you pass semver with `lyre publish
--version`. Lyrebird never executes `scripts/`; they are stored and served as
files.

## 5. Publish, update, and retire

Publish a new skill:

```bash
uv run lyre publish ./pdf-redlines --version 1.0.0
# published local/pdf-redlines@1.0.0 (sha256:…)
```

Update it:

1. Edit the directory.
2. Publish with the next semver — **you choose it**; there is no auto-bump and
   no prescribed rule for which digit moves (typical convention: patch =
   wording/fixes, minor = new instructions/capabilities, major = incompatible
   instructions/requirements):
   ```bash
   uv run lyre publish ./pdf-redlines --version 1.1.0
   ```
3. Publishing a higher stable version automatically updates the computed
   `latest`. Named channels stay where you set them unless you move them:
   ```bash
   uv run lyre channel set local/pdf-redlines stable 1.1.0
   ```
4. Bundles store exact pins, so re-pin and re-pull hosts:
   ```bash
   uv run lyre bundle add dev-skills local/pdf-redlines@1.1.0   # or @latest / @stable
   uv run lyre pull dev-skills --into ~/.claude/skills
   ```

Rules:

- **Immutable**: republishing the same version with identical bytes is an
  idempotent success (`200`); same version with different bytes fails with
  `409 version_exists`. You cannot overwrite or delete a version.
- **Prereleases**: `1.2.0-beta.1` is accepted; it never becomes `latest`. Use
  it by exact version or point an explicit channel at it.
- **Yank** a bad release instead of deleting it:
  ```bash
  uv run lyre yank local/pdf-redlines@1.1.0
  uv run lyre unyank local/pdf-redlines@1.1.0
  ```
  Yanking recomputes `latest` (falls back to the next highest stable
  non-yanked version). Exact pins and archives still resolve with `"yanked":
  true`; channel resolution skips/refuses yanked targets (`409 version_yanked`).
- **Channels**:
  ```bash
  uv run lyre channel set local/pdf-redlines stable 1.0.1
  uv run lyre channel remove local/pdf-redlines stable
  ```
  `latest` is reserved (`422 invalid_channel`); channel names cannot look like a
  semver version.

## 6. Bundles and channels

Bundles are named sets of exact pins. Each pin mutation bumps the bundle's
`revision` (starts at `0` on create).

```bash
uv run lyre bundle create dev-skills
uv run lyre bundle add dev-skills local/code-review@1.0.0      # exact
uv run lyre bundle add dev-skills local/pdf@stable             # channel → resolved to exact now
uv run lyre bundle add dev-skills local/release-notes          # omitted → latest → exact now
uv run lyre bundle show dev-skills
uv run lyre bundle list
uv run lyre bundle remove dev-skills local/release-notes
```

Adding with `@channel` or without a version resolves **at add time** to a
concrete `version#digest` pin. Adding the same skill again replaces its pin.
Bundles carry no activation rules — the host decides what to put in the prompt
vs fetch on demand. Resolving a bundle always returns the current revision's
pins; pin a bundle in a host lockfile (below) to stay on a revision.

## 7. Pulling skills into a directory

`lyre pull` materializes resolved skills as a filesystem tree and records what
it wrote:

```bash
uv run lyre pull dev-skills --into ~/.claude/skills           # a bundle
uv run lyre pull --all --into ./skills                        # every current skill
uv run lyre pull --selector local/pdf@1.0.0 --selector local/code-review@stable --into ./skills
```

- `--into` is required; there is no magic default target.
- Layout: `<into>/<skill-name>/SKILL.md` plus resources; `<into>/.lyrebird.lock.json`
  records `lockfile_version`, `tenant`, `mode` (`bundle` / `all` / `selectors`),
  `bundle` (`{name, revision}` or null), `pins` (`[{id, version, digest}]`) and
  `files` (every path written, relative to `<into>`).
- Every fetched file's SHA-256 and the version's tree digest are verified before
  writing; a mismatch fails with `digest_mismatch` and writes nothing.
- Re-pulling updates files and **prunes only files listed in the previous
  lockfile** (empty directories are cleaned up).
- It refuses to overwrite files it did not create unless `--force` is passed
  (`pull_conflict`). This protects hand-managed files in the same directory.
- A malformed existing lockfile is reported as `invalid_lockfile` rather than
  overwritten.

## 8. Consuming skills from a host

### 8a. Filesystem (Claude Code, Flock, Codex, deepagents)

Point `lyre pull` at the directory the framework reads, or download a
deterministic archive:

```bash
# one skill version
curl -fsS http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/archive | tar -xz -C ./skills
# zip instead
curl -fsS "http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/archive?format=zip" -o pdf.zip
# a bundle (extracts skill directories + .lyrebird.lock.json at the root)
curl -fsS http://127.0.0.1:8788/v1/bundles/local/dev-skills/archive | tar -xz -C ./skills
```

Archives match the `lyre pull` layout (`<skill-name>/…`) and are deterministic:
same content → identical bytes (sorted entries, fixed mtime, uid/gid 0, mode
0644).

### 8b. Raw HTTP assets (any language, no MCP)

```bash
BASE=http://127.0.0.1:8788

# index as JSON: entries carry relative body_url / manifest_url / archive_url,
# plus top-level base_url (scheme://host:port)
curl -s -X POST $BASE/v1/resolve -H 'content-type: application/json' -d '{}'

# index as a ready-to-inject prompt block
curl -s -X POST "$BASE/v1/resolve?format=prompt" -H 'content-type: application/json' -d '{}'

# fetch the body of the resolved version, then resources on demand
curl -s $BASE/v1/skills/local/pdf/versions/1.0.0/body
curl -s $BASE/v1/skills/local/pdf/versions/1.0.0/files/references/reference.md
```

Resolve body options: exactly one of `{"bundle": "dev-skills"}`,
`{"selectors": ["local/pdf@stable"]}`, or `{}` (all current). Optional
`"tenant"` defaults to `local`. Requesting a different format than `json` or
`prompt` returns `422 invalid_request`.

Caching:

- Versioned assets (`body`, `files`, skill `archive`) return
  `Cache-Control: private, max-age=31536000, immutable` and `ETag`; send
  `If-None-Match` to get `304`.
- Mutable responses (`resolve`, list, summary, bundle archive) return
  `Cache-Control: no-cache`; resolve and bundle archive carry `ETag` for
  revalidation.
- Archives: `Content-Type` `application/gzip` or `application/zip`,
  `Content-Disposition: attachment; filename="…"`. Bundle archive adds
  `X-Lyrebird-Bundle-Revision` and embeds `.lyrebird.lock.json`.

### 8c. MCP (`lyre mcp`)

`lyre mcp` is a stdio MCP server spawned by the host; it proxies to the daemon
over HTTP using the same config. Register it in an MCP-capable host:

```bash
# Claude Code (user scope; remove with: claude mcp remove lyre -s user)
claude mcp add --transport stdio --scope user lyre -- /Users/blackmount8/_repository/lyrebird/.venv/bin/lyre mcp
```

Generic host config:

```json
{"mcpServers": {"lyre": {"command": "/absolute/path/to/lyre", "args": ["mcp"]}}}
```

Tools:

| Tool | Input | Returns |
|---|---|---|
| `resolve_skills` | `{bundle?, selectors?}` | same JSON object as `POST /v1/resolve` |
| `list_skills` | `{q?}` | published skills with channels/current version |
| `load_skill` | `{skill, version?}` | `{id, tenant, name, version, digest, yanked, description, body, files}` |
| `read_skill_file` | `{skill, path, version?}` | `{skill, version, path, size, encoding, content}` — utf-8 text or base64 (256 KiB cap) |

`skill` is `tenant/name`; selector syntax (`local/pdf@stable`) is accepted, and
`version` defaults to `latest`. MCP is pull-based: the model calls
`resolve_skills` for the index and `load_skill` for the body; nothing is
injected automatically. If the daemon is unreachable, a tool returns an MCP
error naming the URL and hinting `lyre serve`.

MCP is one path among three: use **HTTP API** when a host builds its own prompt;
use **`lyre pull` / archives** for frameworks that read skill directories; use
**MCP** for hosts without a native skill loader or when you want the live
registry without syncing files.

## 9. CLI reference

Global flags (before the command): `--url URL`, `--tenant T`, `--config PATH`,
`--version`. Exit code `0` on success, `1` on a Lyrebird/CLI error
(`error: <code>: <message>` on stderr), `2` on usage/config/bind-guard errors.

| Command | Notes |
|---|---|
| `lyre serve [--host H] [--port P] [--data-dir D] [--tenant T] [--unsafe-no-auth]` | foreground daemon |
| `lyre publish <dir> --version X` | validates frontmatter + files, publishes a version |
| `lyre list [--q Q]` | list/search skills |
| `lyre show <skill> [--version X]` | summary JSON, or version manifest JSON |
| `lyre channel set <skill> <channel> <version>` / `channel remove <skill> <channel>` | manage named pointers |
| `lyre yank <skill>@<version>` / `unyank <skill>@<version>` | yank / un-yank |
| `lyre bundle create <name>` / `list` / `show <name>` | bundles |
| `lyre bundle add <bundle> <skill[@version\|@channel]>` / `remove <bundle> <skill>` | pins |
| `lyre resolve --all` / `--bundle <name>` / `<selector>...` | JSON index (prints pretty JSON) |
| `lyre pull <bundle>` / `--all` / `--selector <sel>...` `--into <dir> [--force]` | materialize + lockfile |
| `lyre mcp` | stdio MCP server |
| `lyre service install` / `uninstall` / `status` | launchd agent `local.lyrebird` |

`<skill>` may be `tenant/name` or just `name` for the default tenant. `lyre
pull` requires exactly one mode: a bundle name, `--all`, or one or more
`--selector` flags.

## 10. HTTP API quick reference

Base `http://127.0.0.1:8788`; JSON unless noted. Errors use
`{"error": {"code": "...", "message": "...", "details": {...}?}}`. Full details
and payloads: [`2026-12-17-http-contract.md`](design/2026-12-17-http-contract.md).

| Method & path | Purpose |
|---|---|
| `GET /health` | liveness: `{"status":"ok","version":"0.1.0","db":"ok"}` |
| `POST /v1/skills/{tenant}/{name}/versions` | publish (`version` + `files: [{path, content_base64}]`) |
| `GET /v1/skills?q=&tenant=` | list/search |
| `GET /v1/skills/{tenant}/{name}` | skill summary |
| `GET /v1/skills/{tenant}/{name}/versions/{version}` | version manifest |
| `GET /v1/skills/{tenant}/{name}/versions/{version}/body` | raw `SKILL.md` |
| `GET /v1/skills/{tenant}/{name}/versions/{version}/files/{path}` | raw resource file |
| `GET /v1/skills/{tenant}/{name}/versions/{version}/archive[?format=tar.gz\|zip]` | deterministic skill archive |
| `POST …/versions/{version}/yank` / `unyank` | yank / un-yank |
| `PUT`/`DELETE /v1/skills/{tenant}/{name}/channels/{channel}` | set (`{"version":"1.0.1"}`) / remove channel |
| `POST /v1/bundles/{tenant}/{name}` | create bundle (`201`) |
| `GET /v1/bundles?tenant=` / `GET /v1/bundles/{tenant}/{name}` | list / show bundles |
| `PUT`/`DELETE /v1/bundles/{tenant}/{name}/pins/{skill_name}` | add/replace pin (`{"version":"stable"}`) / remove pin |
| `GET /v1/bundles/{tenant}/{name}/archive[?format=tar.gz\|zip]` | deterministic bundle archive |
| `POST /v1/resolve[?format=json\|prompt]` | resolve index (JSON or prompt-catalogue markdown) |
| `GET /openapi.json`, `GET /docs` | OpenAPI 3.1 spec, Swagger UI |

Common codes: `404` `skill_not_found`, `version_not_found`, `file_not_found`,
`bundle_not_found`, `pin_not_found`, `channel_not_found`; `409`
`version_exists`, `channel_reserved`, `version_yanked`, `bundle_exists`,
`digest_mismatch`; `422` `invalid_request`, `invalid_skill`,
`invalid_version`, `invalid_channel`, `invalid_bundle_name`,
`invalid_selector`.

## 11. Configuration reference

| Setting | Config key | Env | Default |
|---|---|---|---|
| Client daemon URL | `server_url` | `LYREBIRD_URL` | `http://127.0.0.1:8788` |
| Default tenant | `tenant` | `LYREBIRD_TENANT` | `local` |
| Server bind host | `host` | `LYREBIRD_HOST` | `127.0.0.1` |
| Server port | `port` | `LYREBIRD_PORT` | `8788` |
| Data directory | `data_dir` | `LYREBIRD_DATA_DIR` | `~/.local/share/lyrebird` |
| Config path | — | `LYREBIRD_CONFIG` | `~/.config/lyrebird/config.toml` |

Precedence: CLI flags > environment > `config.toml` > defaults. Unknown keys in
`config.toml` are ignored.

## 12. Operations and security

- **Security model (v1):** no authentication; loopback-only. Anyone who can
  reach the port can read and publish skills. Never bind a non-loopback host
  without understanding `--unsafe-no-auth`; use `tailscale serve` in front of
  loopback for remote access. Skills' scripts are stored/served, never executed
  by Lyrebird.
- **Backup / restore:** the whole state is `~/.local/share/lyrebird/`
  (`lyrebird.db` + `blobs/`). Stop the daemon (or copy with the DB idle) and
  copy the directory; restore by replacing it and restarting. Also back up
  `~/.config/lyrebird/config.toml` if you use one.
- **Inspect the daemon:** `lyre service status`, `curl -s
  http://127.0.0.1:8788/health`, `tail -f ~/Library/Logs/lyrebird/lyrebird.log`.
- **Change the port:** set `port` (and `server_url` to match) in config, then
  `lyre service install` to reload the plist.
- **Uninstall the agent:** `lyre service uninstall` (data is untouched).

## 13. Troubleshooting

| Symptom | Cause / fix |
|---|---|
| `daemon_unreachable: … — run \`lyre serve\`` | daemon isn't running (or wrong URL). Check `lyre service status`; run `lyre service install` or `lyre serve`. |
| `service status` says `unexpected service at …` | another app is answering on the port (this happened with Hermes on 8787). Change `port` (and `server_url`) or stop the other app. |
| `service status`: plist missing / launchd not loaded | run `lyre service install`. Check `~/Library/Logs/lyrebird/lyrebird.log` for bind errors. |
| `409 version_exists` on publish | that semver already exists with different bytes — publish a new version (or re-check your edits). |
| `422 invalid_skill` | frontmatter or file validation failed; message says which field/path. Common: frontmatter `name` ≠ published name, unknown frontmatter field, missing `SKILL.md`, path has `..`. |
| `404 version_not_found` with a channel-like selector | channel doesn't exist on that skill, or channel points at a yanked version (`409 version_yanked`). Check `lyre show <skill>`. |
| `pull_conflict` | pull would overwrite files it didn't write; move them or use `--force`. |
| `digest_mismatch` during pull | server content doesn't match manifest/digest (corrupt blob or tampered data dir) — restore the blob/db from backup; nothing was written for that pull. |
| `invalid_lockfile` | existing `.lyrebird.lock.json` is malformed; fix or remove it before pulling. |
| MCP shows `Not checked (folder not trusted)` | Claude Code's non-interactive health check refuses untrusted folders; open an interactive session in a trusted project and check `/mcp`, or ask the model to call `resolve_skills`. Real MCP failures look like tool errors with `lyre serve` in the message. |
| Skill published but not visible to framework | check `lyre list`, then re-pull into the directory the framework reads (bundles pin exact versions — re-pin with `lyre bundle add`). |

## 14. Development and checks

```bash
cd ~/_repository/lyrebird
uv sync
uv run ruff check
uv run ruff format --check
uv run ty check
uv run pytest -q
```

- Python floor `>=3.12` (code stays 3.12-compatible); `.python-version` is 3.14.
- CI (`.github/workflows/checks.yml`) runs the same four steps on Python 3.12
  and 3.14 for pushes to `main` and PRs.
- Tests never touch the real launchd agent or the real `~/.claude/skills`;
  MCP tests drive `lyre mcp` through the official SDK stdio client against a
  temporary daemon.

---

*Maintenance: update this manual whenever CLI commands, config keys, endpoints,
or workflows change — the wire contract lives in
[`2026-12-17-http-contract.md`](design/2026-12-17-http-contract.md) and the
settled decisions in
[`2026-12-17-lyrebird.md`](design/2026-12-17-lyrebird.md).*
