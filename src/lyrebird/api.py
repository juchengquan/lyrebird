"""FastAPI application: the /v1 HTTP contract."""

from __future__ import annotations

import base64
import binascii
import mimetypes
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__
from .archive import ARCHIVE_FORMATS, build_archive
from .config import Config, load_config
from .errors import LyrebirdError
from .models import (
    ChannelPutRequest,
    PinPutRequest,
    PublishRequest,
    ResolveRequest,
)
from .render import render_prompt_catalogue
from .service import LyrebirdService

REVALIDATE_CACHE = "no-cache"
IMMUTABLE_CACHE = "private, max-age=31536000, immutable"


def _etag_matches(header_value: str | None, etag: str) -> bool:
    if not header_value:
        return False
    candidates = [part.strip() for part in header_value.split(",")]
    for candidate in candidates:
        if candidate == "*":
            return True
        if candidate.startswith("W/"):
            candidate = candidate[2:].strip()
        if candidate.startswith('"') and candidate.endswith('"') and len(candidate) >= 2:
            candidate = candidate[1:-1]
        if candidate == etag:
            return True
    return False


def create_app(
    config: Config | None = None,
    *,
    data_dir: Path | None = None,
    default_tenant: str | None = None,
) -> FastAPI:
    cfg = config or load_config()
    service = LyrebirdService(
        data_dir=data_dir or cfg.data_dir,
        default_tenant=default_tenant or cfg.tenant,
    )
    app = FastAPI(title="Lyrebird", version=__version__)
    app.state.service = service

    @app.exception_handler(LyrebirdError)
    async def _lyrebird_error(_: Request, exc: LyrebirdError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        errors = exc.errors()
        malformed = any(err.get("type") == "json_invalid" for err in errors)
        details = [
            {
                "loc": list(err.get("loc", [])),
                "message": str(err.get("msg", "")),
                "type": str(err.get("type", "")),
            }
            for err in errors
        ]
        return JSONResponse(
            status_code=400 if malformed else 422,
            content={
                "error": {
                    "code": "invalid_request",
                    "message": "malformed JSON body" if malformed else "request validation failed",
                    "details": {"errors": details},
                }
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = "not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": code, "message": str(exc.detail)}},
        )

    @app.get("/health")
    def health() -> Any:
        ok = service.store.health()
        payload = {
            "status": "ok" if ok else "error",
            "version": __version__,
            "db": "ok" if ok else "error",
        }
        if not ok:
            return JSONResponse(status_code=503, content=payload)
        return payload

    # ---------------------------------------------------------------- publish

    @app.post("/v1/skills/{tenant}/{name}/versions")
    def publish(
        tenant: str,
        name: str,
        payload: PublishRequest,
        response: Response,
    ) -> dict[str, Any]:
        files: list[tuple[str, bytes]] = []
        for item in payload.files:
            try:
                content = base64.b64decode(item.content_base64, validate=True)
            except (binascii.Error, ValueError) as exc:
                raise LyrebirdError(
                    "invalid_request",
                    f"file {item.path!r} has invalid base64 content",
                    422,
                ) from exc
            files.append((item.path, content))
        manifest, created = service.publish(tenant, name, payload.version, files)
        response.status_code = 201 if created else 200
        return manifest

    # ---------------------------------------------------------------- browse / show

    @app.get("/v1/skills")
    def list_skills(
        response: Response,
        q: str | None = None,
        tenant: str | None = None,
    ) -> dict[str, Any]:
        response.headers["Cache-Control"] = REVALIDATE_CACHE
        return service.list_skills(tenant or service.default_tenant, q=q)

    @app.get("/v1/skills/{tenant}/{name}")
    def show_skill(tenant: str, name: str, response: Response) -> dict[str, Any]:
        response.headers["Cache-Control"] = REVALIDATE_CACHE
        return service.get_skill_summary(tenant, name)

    @app.get("/v1/skills/{tenant}/{name}/versions/{version}")
    def show_version(tenant: str, name: str, version: str) -> dict[str, Any]:
        return service.get_version(tenant, name, version)

    # ---------------------------------------------------------------- content

    def _version_asset_headers(info: dict[str, Any]) -> dict[str, str]:
        return {
            "ETag": f'"{info["file_sha"]}"',
            "Cache-Control": IMMUTABLE_CACHE,
            "X-Lyrebird-Version": info["version"],
            "X-Lyrebird-Digest": info["digest"],
            "X-Lyrebird-Yanked": "true" if info["yanked"] else "false",
        }

    @app.get("/v1/skills/{tenant}/{name}/versions/{version}/body")
    def get_body(tenant: str, name: str, version: str, request: Request) -> Response:
        content, info = service.get_body(tenant, name, version)
        headers = _version_asset_headers(info)
        if _etag_matches(request.headers.get("if-none-match"), info["file_sha"]):
            return Response(status_code=304, headers=headers)
        return Response(
            content=content,
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    @app.get("/v1/skills/{tenant}/{name}/versions/{version}/files/{path:path}")
    def get_file(tenant: str, name: str, version: str, path: str, request: Request) -> Response:
        content, info = service.get_file(tenant, name, version, path)
        headers = _version_asset_headers(info)
        if _etag_matches(request.headers.get("if-none-match"), info["file_sha"]):
            return Response(status_code=304, headers=headers)
        media_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
        return Response(content=content, media_type=media_type, headers=headers)

    @app.get("/v1/skills/{tenant}/{name}/versions/{version}/archive")
    def skill_archive(
        tenant: str,
        name: str,
        version: str,
        request: Request,
        format: str = "tar.gz",
    ) -> Response:
        if format not in ARCHIVE_FORMATS:
            raise LyrebirdError(
                "invalid_request",
                f"unsupported archive format {format!r}; use tar.gz or zip",
                422,
            )
        files, info = service.get_skill_archive(tenant, name, version)
        archive_bytes, media_type = build_archive(files, format)
        etag = info["digest"]
        headers = {
            "ETag": f'"{etag}"',
            "Cache-Control": IMMUTABLE_CACHE,
            "Content-Disposition": (f'attachment; filename="{tenant}-{name}-{version}.{format}"'),
        }
        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return Response(content=archive_bytes, media_type=media_type, headers=headers)

    # ---------------------------------------------------------------- yank / unyank

    @app.post("/v1/skills/{tenant}/{name}/versions/{version}/yank")
    def yank_version(tenant: str, name: str, version: str) -> dict[str, Any]:
        return service.set_yanked(tenant, name, version, True)

    @app.post("/v1/skills/{tenant}/{name}/versions/{version}/unyank")
    def unyank_version(tenant: str, name: str, version: str) -> dict[str, Any]:
        return service.set_yanked(tenant, name, version, False)

    # ---------------------------------------------------------------- channels

    @app.put("/v1/skills/{tenant}/{name}/channels/{channel}")
    def put_channel(
        tenant: str, name: str, channel: str, payload: ChannelPutRequest
    ) -> dict[str, Any]:
        return service.set_channel(tenant, name, channel, payload.version)

    @app.delete("/v1/skills/{tenant}/{name}/channels/{channel}")
    def delete_channel(tenant: str, name: str, channel: str) -> dict[str, Any]:
        return service.delete_channel(tenant, name, channel)

    # ---------------------------------------------------------------- bundles

    @app.post("/v1/bundles/{tenant}/{name}")
    def create_bundle(tenant: str, name: str, response: Response) -> dict[str, Any]:
        response.status_code = 201
        return service.create_bundle(tenant, name)

    @app.get("/v1/bundles")
    def list_bundles(tenant: str | None = None) -> dict[str, Any]:
        return service.list_bundles(tenant or service.default_tenant)

    @app.get("/v1/bundles/{tenant}/{name}")
    def get_bundle(tenant: str, name: str) -> dict[str, Any]:
        return service.get_bundle(tenant, name)

    @app.get("/v1/bundles/{tenant}/{name}/archive")
    def bundle_archive(
        tenant: str,
        name: str,
        request: Request,
        format: str = "tar.gz",
    ) -> Response:
        if format not in ARCHIVE_FORMATS:
            raise LyrebirdError(
                "invalid_request",
                f"unsupported archive format {format!r}; use tar.gz or zip",
                422,
            )
        files, info = service.get_bundle_archive(tenant, name)
        archive_bytes, media_type = build_archive(files, format)
        bundle = info["bundle"]
        revision = bundle["revision"]
        etag = info["etag"]
        headers = {
            "ETag": f'"{etag}"',
            "Cache-Control": REVALIDATE_CACHE,
            "X-Lyrebird-Bundle-Revision": str(revision),
            "Content-Disposition": (f'attachment; filename="{tenant}-{name}-r{revision}.{format}"'),
        }
        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        return Response(content=archive_bytes, media_type=media_type, headers=headers)

    @app.put("/v1/bundles/{tenant}/{name}/pins/{skill_name}")
    def put_pin(
        tenant: str,
        name: str,
        skill_name: str,
        payload: PinPutRequest,
    ) -> dict[str, Any]:
        return service.put_pin(tenant, name, skill_name, payload.version)

    @app.delete("/v1/bundles/{tenant}/{name}/pins/{skill_name}")
    def delete_pin(tenant: str, name: str, skill_name: str) -> dict[str, Any]:
        return service.delete_pin(tenant, name, skill_name)

    # ---------------------------------------------------------------- resolve

    @app.post("/v1/resolve")
    def resolve(payload: ResolveRequest, request: Request, format: str = "json") -> Response:
        if format not in ("json", "prompt"):
            raise LyrebirdError(
                "invalid_request",
                f"unsupported resolve format {format!r}; use json or prompt",
                422,
            )
        tenant = payload.tenant or service.default_tenant
        result = service.resolve(tenant, bundle=payload.bundle, selectors=payload.selectors)
        etag = result["etag"]
        headers = {"ETag": f'"{etag}"', "Cache-Control": REVALIDATE_CACHE}
        if _etag_matches(request.headers.get("if-none-match"), etag):
            return Response(status_code=304, headers=headers)
        result = dict(result)
        result["base_url"] = str(request.base_url).rstrip("/")
        if format == "prompt":
            return Response(
                content=render_prompt_catalogue(result),
                media_type="text/markdown; charset=utf-8",
                headers=headers,
            )
        return JSONResponse(content=result, headers=headers)

    return app
