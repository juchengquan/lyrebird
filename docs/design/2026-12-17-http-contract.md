# Lyrebird — HTTP API contract (M0 + M1)

**Status:** draft contract, settled from grilling Q1–Q32; M0 not started.
**Date:** 2026-12-17.
**Base URL:** `http://127.0.0.1:8788` (configurable in `~/.config/lyrebird/config.toml`,
`LYREBIRD_URL` for clients, `LYREBIRD_PORT` / `--port` for the daemon).
**Docs:** FastAPI serves OpenAPI 3.1 at `/openapi.json` and Swagger UI at `/docs`.
**Content type:** `application/json` unless noted. Field names are snake_case.
**Timestamps:** ISO 8601 UTC (`2026-12-17T09:30:00Z`).
**Auth:** none in v1; loopback only.

The CLI (`lyre`) and the MCP server (`lyre mcp`) are both thin HTTP clients of
this contract — neither touches SQLite directly.

## Conventions

- **Tenant** defaults to `local`; path params always spell it out:
  `/v1/skills/{tenant}/{name}`.
- **Skill names and tenant slugs:** `[a-z0-9]+(-[a-z0-9]+)*` (Agent Skills rules:
  ≤64 chars, no leading/trailing/consecutive hyphens).
- **Version:** semver `MAJOR.MINOR.PATCH[-prerelease]`; no build metadata (`+`)
  so versions stay unambiguous in paths and selectors.
- **Channel names:** `[a-z0-9]+(-[a-z0-9]+)*`; `latest` is reserved (computed);
  a channel name may not look like a semver version.
- **Selector:** `tenant/name` (means `latest`), `tenant/name@<version-or-channel>`,
  optionally `tenant/name@… #sha256:<hex>` to assert the digest. In the wire form
  there is no space: `tenant/name[@version|@channel][#sha256:<hex>]`.
- **Error envelope** (every non-2xx JSON error):

```json
{"error": {"code": "version_exists", "message": "local/pdf-redlines@1.0.0 already exists with a different digest", "details": {"id": "local/pdf-redlines", "version": "1.0.0"}}}
```

`details` is optional. FastAPI/pydantic request-validation failures are wrapped
into the same envelope (`code: "invalid_request"`).

## Endpoints

### Health

`GET /health` → `200 {"status": "ok", "version": "0.1.0", "db": "ok"}`

### Publish

`POST /v1/skills/{tenant}/{name}/versions`

```json
{
  "version": "1.0.0",
  "files": [
    {"path": "SKILL.md", "content_base64": "LS0tCm5hbWU6IHBkZi1yZWRsaW5lcwo..."},
    {"path": "references/checklist.md", "content_base64": "..."}
  ]
}
```

- Server validates: non-empty file list; `SKILL.md` present at root; no duplicate
  paths; path rules (no absolute paths, no `..`, no symlinks); Agent Skills
  frontmatter (`name` must equal `{name}`, `description` 1–1024, optional fields
  valid); semver version.
- Server computes per-file SHA-256 and the tree digest `sha256:<hex>` (canonical
  JSON list `{path, sha256, size}` sorted by path). Bytes stored verbatim.
- `201` → version manifest. Republishing the same version with identical bytes
  (same digest) → `200` with the existing manifest. Different bytes → `409
  version_exists`.

Version manifest response:

```json
{
  "id": "local/pdf-redlines",
  "tenant": "local",
  "name": "pdf-redlines",
  "version": "1.0.0",
  "digest": "sha256:aaa",
  "yanked": false,
  "created_at": "2026-12-17T09:30:00Z",
  "frontmatter": {"name": "pdf-redlines", "description": "Produce a redlined PDF review. Use when the user asks to mark up or review a PDF."},
  "files": [
    {"path": "SKILL.md", "size": 1234, "sha256": "…"},
    {"path": "references/checklist.md", "size": 567, "sha256": "…"}
  ]
}
```

### Browse / show

- `GET /v1/skills?q=&tenant=local` → `200 {"skills": [SkillSummary]}` (q filters
  case-insensitively over id/name/description). `Cache-Control: no-cache`.
- `GET /v1/skills/{tenant}/{name}` → `200 SkillSummary`: `{id, tenant, name,
  description, channels: {"latest": "1.1.0", "stable": "1.0.1"}, latest: "1.1.0",
  versions: ["1.0.0", "1.0.1", "1.1.0"]}`. `latest` is null when every version
  is yanked. `Cache-Control: no-cache`.
- `GET /v1/skills/{tenant}/{name}/versions/{version}` → `200` version manifest.
  `{version}` must be an exact semver (not a channel).

### Content

Versioned assets (`body`, `files`, skill `archive`) are immutable-cacheable:
headers include `Cache-Control: private, max-age=31536000, immutable`, an
`ETag`, and `If-None-Match` matching it returns `304` with an empty body.
Yanked versions remain fetchable by exact version.

- `GET /v1/skills/{tenant}/{name}/versions/{version}/body` → raw `SKILL.md` bytes
  (`text/markdown; charset=utf-8`). Headers: `ETag: "<file-sha>"`,
  `Cache-Control: private, max-age=31536000, immutable`, `X-Lyrebird-Version`,
  `X-Lyrebird-Digest`, `X-Lyrebird-Yanked: true|false`.
- `GET /v1/skills/{tenant}/{name}/versions/{version}/files/{path}` → raw file
  bytes (content-type from extension, fallback `application/octet-stream`).
  Headers: `ETag: "<file-sha>"`, `Cache-Control: private, max-age=31536000,
  immutable`, `X-Lyrebird-Version`, `X-Lyrebird-Digest`,
  `X-Lyrebird-Yanked: true|false`. Missing file → `404 file_not_found`;
  traversal → `404`/`422`.
- `GET /v1/skills/{tenant}/{name}/versions/{version}/archive?format=tar.gz|zip`
  → a deterministic archive of the skill directory. Default `format=tar.gz`;
  anything else → `422 invalid_request`. Layout matches `lyre pull --into`:
  `<skill-name>/SKILL.md` plus resources. Bytes are deterministic for the same
  content: sorted entries, fixed mtime `0` (zip `1980-01-01 00:00:00`),
  uid/gid `0`, mode `0644`, no archive name. Headers: `Content-Type`
  `application/gzip` or `application/zip`, `Content-Disposition: attachment;
  filename="<tenant>-<name>-<version>.<format>"`, `ETag: "<tree-digest>"`,
  `Cache-Control: private, max-age=31536000, immutable`; `If-None-Match` →
  `304`. Exact versions, including yanked ones, are fetchable.

### Yank / unyank

- `POST /v1/skills/{tenant}/{name}/versions/{version}/yank` → `200` manifest
  (`yanked: true`); idempotent.
- `POST /v1/skills/{tenant}/{name}/versions/{version}/unyank` → `200` manifest
  (`yanked: false`); idempotent.

Yanked versions are excluded from `latest` and from channel resolution; exact
pins still resolve (flagged `yanked: true`) and content stays fetchable.

### Channels

- `PUT /v1/skills/{tenant}/{name}/channels/{channel}` body
  `{"version": "1.0.1"}` → `200 {"channel": "stable", "version": "1.0.1",
  "digest": "sha256:ccc"}`. Setting `latest` → `409 channel_reserved`; pointing
  at a yanked version → `409 version_yanked`; unknown version → `404
  version_not_found`.
- `DELETE /v1/skills/{tenant}/{name}/channels/{channel}` → `200 {"removed":
  "stable"}`; unknown channel → `404 channel_not_found`.

### Bundles

Bundles are tenant-scoped named sets of exact pins, each with a monotonically
increasing `revision` (starts at `0` on create; every pin mutation bumps it).

- `POST /v1/bundles/{tenant}/{name}` → `201 {"tenant", "name", "revision": 0,
  "pins": []}`; existing name → `409 bundle_exists`.
- `GET /v1/bundles/{tenant}/{name}` → `200` bundle.
- `GET /v1/bundles?tenant=local` → `200 {"bundles": [Bundle]}`.
- `PUT /v1/bundles/{tenant}/{name}/pins/{skill_name}` body
  `{"version": "stable"}` (version or channel name; resolves to a concrete
  version + digest at pin time) → `200` bundle with the pin added/replaced
  (pin shape `{"id": "local/pdf-redlines", "version": "1.0.1", "digest":
  "sha256:ccc"}`). Unknown skill/version → `404`.
- `DELETE /v1/bundles/{tenant}/{name}/pins/{skill_name}` → `200` bundle without
  that pin; absent pin → `404 pin_not_found`.
- `GET /v1/bundles/{tenant}/{name}/archive?format=tar.gz|zip` → a deterministic
  archive of the bundle's current revision: `<skill-name>/…` directories for
  every pin plus `.lyrebird.lock.json` at the archive root (lockfile shape as
  written by `lyre pull`: `lockfile_version`, `tenant`, `mode: "bundle"`,
  `bundle: {name, revision}`, `pins`, `files`). Headers: `Content-Type`,
  `Content-Disposition: attachment; filename="<tenant>-<name>-r<revision>.<format>"`,
  `ETag` (same value resolve computes for the bundle), `Cache-Control: no-cache`,
  `X-Lyrebird-Bundle-Revision`; `If-None-Match` → `304`. Missing bundle → `404
  bundle_not_found`.

### Resolve

`POST /v1/resolve`

Exactly one of:

```json
{"tenant": "local", "bundle": "flock-default"}
```
```json
{"tenant": "local"}
```
(all current: non-yanked `latest` per skill)
```json
{"tenant": "local", "selectors": ["local/pdf-redlines@stable", "local/git-conventions@0.3.0"]}
```

Sending both `bundle` and `selectors` → `422 invalid_request`. `tenant` is
optional and defaults to the configured default tenant (`local`).

Query `?format=json` (default) or `?format=prompt`.

Response `200` for `format=json` (header `ETag: "<etag>"`, `Cache-Control:
no-cache`; body carries the etag unquoted):

```json
{
  "tenant": "local",
  "bundle": {"name": "flock-default", "revision": 2},
  "etag": "<hex>",
  "base_url": "http://127.0.0.1:8788",
  "skills": [
    {
      "id": "local/pdf-redlines",
      "tenant": "local",
      "name": "pdf-redlines",
      "version": "1.0.1",
      "digest": "sha256:ccc",
      "yanked": false,
      "description": "Produce a redlined PDF review. Use when the user asks to mark up or review a PDF.",
      "body_url": "/v1/skills/local/pdf-redlines/versions/1.0.1/body",
      "manifest_url": "/v1/skills/local/pdf-redlines/versions/1.0.1",
      "archive_url": "/v1/skills/local/pdf-redlines/versions/1.0.1/archive"
    }
  ]
}
```

`base_url` is derived from the request URL (scheme/host/port, no trailing
slash); all `*_url` fields stay relative so paths remain stable behind a proxy.
`bundle` is `null` when resolving all/selectors. `If-None-Match` matching the
ETag → `304` with empty body.

`format=prompt` returns the same resolved result as `text/markdown;
charset=utf-8` with the same `ETag` and `Cache-Control: no-cache`:

```
## Available skills

- pdf-redlines (local/pdf-redlines@1.0.1) — Produce a redlined PDF review. Use when the user asks to mark up or review a PDF.
```

(One line per resolved skill: `- <name> (<id>@<version>) — <description>`, with
description whitespace collapsed. No skills → `## Available skills` then
`(none)`.) An unknown `format` → `422 invalid_request`.

Unknown skill/version in a selector → `404 skill_not_found` /
`version_not_found`; `#digest` mismatch → `409 digest_mismatch`. A selector
that names an exact yanked version resolves to it with `yanked: true`;
channel/`latest` selectors skip yanked versions.

## Error codes

| HTTP | code | When |
|---|---|---|
| 400 | `invalid_request` | Malformed JSON / body |
| 404 | `skill_not_found`, `version_not_found`, `file_not_found`, `bundle_not_found`, `pin_not_found`, `channel_not_found` | Lookup misses |
| 409 | `version_exists` | Same semver, different digest |
| 409 | `channel_reserved` | Trying to set `latest` |
| 409 | `version_yanked` | Channel pointed at a yanked version |
| 409 | `bundle_exists` | Creating an existing bundle |
| 409 | `digest_mismatch` | Selector `#digest` does not match resolved content |
| 422 | `invalid_request` | Request-schema validation failed |
| 422 | `invalid_skill` | Frontmatter / path / file-set validation failed |
| 422 | `invalid_version`, `invalid_channel`, `invalid_bundle_name`, `invalid_selector` | Naming/syntax rules |

## CLI → endpoint mapping

| CLI | HTTP |
|---|---|
| `lyre serve` | runs the daemon |
| `lyre publish <dir> --version X [--tenant local]` | `POST /v1/skills/{tenant}/{name}/versions` |
| `lyre list [--q]` | `GET /v1/skills` |
| `lyre show <tenant/name> [--version X]` | `GET /v1/skills/{tenant}/{name}` (+ `/versions/{v}`) |
| `lyre channel set <tenant/name> <channel> <version>` / `remove` | `PUT` / `DELETE /v1/skills/{tenant}/{name}/channels/{channel}` |
| `lyre yank|unyank <tenant/name>@<version>` | `POST …/versions/{version}/yank` (or `/unyank`) |
| `lyre bundle create|show|list` | `POST`/`GET /v1/bundles/…` |
| `lyre bundle add|remove <bundle> <skill[@ver]>` | `PUT`/`DELETE /v1/bundles/{tenant}/{bundle}/pins/{skill}` |
| `lyre resolve <bundle|--all|selectors…>` | `POST /v1/resolve` |
| `lyre pull <bundle|--all|--selector S…> --into <dir>` | `POST /v1/resolve` + `GET` manifest/body/files per pin |
| archive fetch (curl / any HTTP client) | `GET /v1/skills/{t}/{n}/versions/{v}/archive`, `GET /v1/bundles/{t}/{b}/archive` |
| prompt catalogue (curl / any HTTP client) | `POST /v1/resolve?format=prompt` |
| `lyre service status` | `GET /health` |

## MCP (`lyre mcp`, M1) → HTTP mapping

No new HTTP endpoints in M1; the stdio MCP server proxies to the same routes:

| MCP tool | HTTP calls |
|---|---|
| `resolve_skills` | `POST /v1/resolve` |
| `list_skills` | `GET /v1/skills` |
| `load_skill` | `POST /v1/resolve` (selector) → `GET` manifest → `GET …/body` |
| `read_skill_file` | `GET /v1/skills/{tenant}/{name}/versions/{version}/files/{path}` |

Unreachable daemon → MCP tool error `isError: true`, message names the URL and
hints `lyre serve`.
