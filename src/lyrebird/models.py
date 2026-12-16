"""Request models (pydantic v2) for the /v1 HTTP API."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PublishFile(_Strict):
    path: str
    content_base64: str


class PublishRequest(_Strict):
    version: str
    files: list[PublishFile]


class ChannelPutRequest(_Strict):
    version: str


class PinPutRequest(_Strict):
    version: str


class ResolveRequest(_Strict):
    tenant: str | None = None
    bundle: str | None = None
    selectors: list[str] | None = None
