# Lyrebird Host Guide — HTTP Asset API

For programmatic HTTP clients: any language, curl, SDK-less hosts, or agents
with a web-fetch tool. No MCP server or CLI is required.

Base URL: `http://127.0.0.1:8788` (see [Configuration](manual.md#10-configuration-reference)).
Exact wire shapes and edge cases live in the
[HTTP contract](design/2026-12-17-http-contract.md).

## Resolve: the index

`POST /v1/resolve` takes exactly one of:

```json
{"bundle": "dev-skills"}
```
```json
{"selectors": ["local/pdf@stable", "local/code-review@1.0.0"]}
```
```json
{}
```

`{}` returns every current skill (non-yanked `latest` per skill). Optional
`"tenant"` defaults to `local`. Sending both `bundle` and `selectors` is
`422 invalid_request`.

`format=json` (default) returns the machine-readable index:

```json
{
  "tenant": "local",
  "bundle": {"name": "dev-skills", "revision": 4},
  "etag": "<hex>",
  "base_url": "http://127.0.0.1:8788",
  "skills": [
    {
      "id": "local/pdf",
      "tenant": "local",
      "name": "pdf",
      "version": "1.0.0",
      "digest": "sha256:…",
      "yanked": false,
      "description": "Use this skill whenever the user wants to do anything with PDF files…",
      "body_url": "/v1/skills/local/pdf/versions/1.0.0/body",
      "manifest_url": "/v1/skills/local/pdf/versions/1.0.0",
      "archive_url": "/v1/skills/local/pdf/versions/1.0.0/archive"
    }
  ]
}
```

- `base_url` is derived from the request URL (scheme/host/port, no trailing
  slash). The `*_url` fields stay relative so paths remain stable behind a
  proxy — join them yourself: `base_url + body_url`.
- The index is always concrete: channels resolve to a version + digest at
  request time. Exact yanked pins resolve with `"yanked": true`; channel and
  `latest` selectors skip yanked versions.
- `#sha256:<digest>` on a selector asserts the content digest; a mismatch is
  `409 digest_mismatch`.
- Response carries `ETag: "<etag>"` and `Cache-Control: no-cache`. Send the
  ETag back as `If-None-Match` to get `304` when nothing changed.

```bash
curl -s -X POST http://127.0.0.1:8788/v1/resolve \
  -H 'content-type: application/json' -d '{"bundle":"dev-skills"}'
```

### Prompt catalogue (`?format=prompt`)

`POST /v1/resolve?format=prompt` returns the same resolved result as
`text/markdown; charset=utf-8` for hosts that inject a catalogue block into a
system prompt — same `ETag` and `Cache-Control: no-cache`:

```markdown
## Available skills

- code-review (local/code-review@1.0.0) — Reviewing a diff or a set of source files for defects — correctness, error handling, and tests — and reporting findings with enough evidence to act on.
- pdf (local/pdf@1.0.0) — Use this skill whenever the user wants to do anything with PDF files…
```

One line per skill: `- <name> (<id>@<version>) — <description>` (description
whitespace is collapsed). No skills → `## Available skills` then `(none)`. Any
other `format` value → `422 invalid_request`.

```bash
curl -s -X POST 'http://127.0.0.1:8788/v1/resolve?format=prompt' \
  -H 'content-type: application/json' -d '{}'
```

## Raw assets

Bodies and resources are fetched by exact version from the `*_url` fields:

```bash
# full SKILL.md (raw bytes, text/markdown; charset=utf-8)
curl -s http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/body

# any resource file (content-type by extension, fallback application/octet-stream)
curl -s http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0/files/references/reference.md

# manifest: frontmatter, digest, file list with sizes and sha256
curl -s http://127.0.0.1:8788/v1/skills/local/pdf/versions/1.0.0
```

Versioned assets (`body`, `files`, skill archive) are immutable:

- `Cache-Control: private, max-age=31536000, immutable`
- `ETag` (quoted file SHA-256 for body/files; quoted tree digest for archive)
- `If-None-Match` matching the ETag → `304 Not Modified`, empty body
- `X-Lyrebird-Version`, `X-Lyrebird-Digest`, `X-Lyrebird-Yanked: true|false`

Exact versions, including yanked ones, remain fetchable here.

## Archives

Deterministic archives of a skill version or a whole bundle:

```bash
BASE=http://127.0.0.1:8788

# one skill version — tar.gz (default) or ?format=zip
curl -fsS $BASE/v1/skills/local/pdf/versions/1.0.0/archive | tar -xz -C ./skills
curl -fsS "$BASE/v1/skills/local/pdf/versions/1.0.0/archive?format=zip" -o pdf.zip

# a bundle: current revision's skills + .lyrebird.lock.json at the archive root
curl -fsS $BASE/v1/bundles/local/dev-skills/archive | tar -xz -C ./skills
```

- Endpoints: `GET /v1/skills/{tenant}/{name}/versions/{version}/archive` and
  `GET /v1/bundles/{tenant}/{name}/archive`.
- `?format=tar.gz` (default) or `zip`; anything else → `422 invalid_request`.
- Layout matches `lyre pull`: `<skill-name>/SKILL.md` plus resources; a bundle
  archive also contains `.lyrebird.lock.json` (`lockfile_version`, `tenant`,
  `mode: "bundle"`, `bundle: {name, revision}`, `pins`, `files`).
- Deterministic bytes for the same content: sorted entries, fixed mtime `0`
  (zip `1980-01-01 00:00:00`), uid/gid `0`, mode `0644`, no archive name.
- Headers: `Content-Type` `application/gzip` or `application/zip`,
  `Content-Disposition: attachment; filename="<tenant>-<name>-<version>.<format>"`
  (bundle: `"<tenant>-<name>-r<revision>.<format>"`).
- Skill archive: `ETag: "<tree-digest>"`, `Cache-Control: private,
  max-age=31536000, immutable`, 304 supported.
- Bundle archive: `ETag` equal to resolve's bundle ETag, `Cache-Control:
  no-cache`, `X-Lyrebird-Bundle-Revision: <revision>`, 304 supported; the
  archive reflects the bundle's current revision.

## Endpoint quick reference

| Method & path | Purpose |
|---|---|
| `GET /health` | liveness + version + db |
| `POST /v1/skills/{tenant}/{name}/versions` | publish (`{"version": "1.0.0", "files": [{"path": "SKILL.md", "content_base64": "…"}]}`) |
| `GET /v1/skills?q=&tenant=` | list/search |
| `GET /v1/skills/{tenant}/{name}` | skill summary (channels, latest, versions) |
| `GET /v1/skills/{tenant}/{name}/versions/{version}` | version manifest |
| `GET /v1/skills/{tenant}/{name}/versions/{version}/body` | raw `SKILL.md` |
| `GET /v1/skills/{tenant}/{name}/versions/{version}/files/{path}` | raw resource file |
| `GET /v1/skills/{tenant}/{name}/versions/{version}/archive[?format=tar.gz\|zip]` | deterministic skill archive |
| `POST /v1/skills/{tenant}/{name}/versions/{version}/yank` / `unyank` | yank / un-yank |
| `PUT`/`DELETE /v1/skills/{tenant}/{name}/channels/{channel}` | set (`{"version":"1.0.1"}`) / remove named channel |
| `POST /v1/bundles/{tenant}/{name}` | create bundle (`201`) |
| `GET /v1/bundles?tenant=` / `GET /v1/bundles/{tenant}/{name}` | list / show bundles |
| `PUT`/`DELETE /v1/bundles/{tenant}/{name}/pins/{skill_name}` | add/replace pin (`{"version":"stable"}`) / remove pin |
| `GET /v1/bundles/{tenant}/{name}/archive[?format=tar.gz\|zip]` | deterministic bundle archive |
| `POST /v1/resolve[?format=json\|prompt]` | resolve index |
| `GET /openapi.json`, `GET /docs` | OpenAPI 3.1 spec, Swagger UI |

## Error envelope and common codes

Every non-2xx JSON error is
`{"error": {"code": "<snake_case>", "message": "<human>", "details": {...}?}}`.

| HTTP | code | When |
|---|---|---|
| 404 | `skill_not_found`, `version_not_found`, `file_not_found`, `bundle_not_found`, `pin_not_found`, `channel_not_found` | lookup misses |
| 409 | `version_exists` | same semver, different bytes |
| 409 | `channel_reserved`, `version_yanked` | `latest` is reserved; channel points at a yanked version |
| 409 | `bundle_exists` | creating an existing bundle |
| 409 | `digest_mismatch` | selector/pin digest does not match content |
| 422 | `invalid_request` | request/schema/format validation failed |
| 422 | `invalid_skill` | frontmatter/path/file-set validation failed |
| 422 | `invalid_version`, `invalid_channel`, `invalid_bundle_name`, `invalid_selector` | naming/syntax rules |

See also: [MCP host guide](host-mcp.md) · [Manual](manual.md) ·
[Full HTTP contract](design/2026-12-17-http-contract.md)
