"""Thin HTTP client for the Lyrebird daemon (used by the CLI and MCP server)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .errors import LyrebirdError


class Client:
    def __init__(self, base_url: str, timeout: float = 15.0) -> None:
        parsed = urllib.parse.urlparse(base_url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError(f"unsupported daemon URL scheme: {base_url!r}")
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def _request(
        self,
        method: str,
        path: str,
        json_body: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, bytes, dict[str, str]]:
        if not path.startswith("/"):
            path = "/" + path
        url = self.base_url + path
        data = None
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        request = urllib.request.Request(  # noqa: S310  # scheme checked in __init__
            url, data=data, method=method, headers=req_headers
        )
        try:
            with urllib.request.urlopen(  # noqa: S310  # http/https only
                request, timeout=self.timeout
            ) as response:
                body = response.read()
                return response.status, body, dict(response.headers.items())
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            code = f"http_{exc.code}"
            message = (
                raw.decode("utf-8", errors="replace").strip() or exc.reason or "request failed"
            )
            details = None
            try:
                parsed = json.loads(raw.decode("utf-8"))
                if isinstance(parsed, dict) and isinstance(parsed.get("error"), dict):
                    err = parsed["error"]
                    code = str(err.get("code", code))
                    message = str(err.get("message", message))
                    details = err.get("details")
            except (ValueError, UnicodeDecodeError):
                pass
            raise LyrebirdError(code, message, status=exc.code, details=details) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise LyrebirdError(
                "daemon_unreachable",
                f"Lyrebird daemon not reachable at {self.base_url} — run `lyre serve` ({reason})",
                status=0,
            ) from exc

    def json(
        self,
        method: str,
        path: str,
        body: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        _, raw, _ = self._request(method, path, json_body=body, headers=headers)
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            raise LyrebirdError(
                "invalid_response", f"server returned invalid JSON for {method} {path}", 502
            ) from exc

    def raw(self, method: str, path: str) -> bytes:
        _, raw, _ = self._request(method, path)
        return raw

    # convenience wrappers mirroring the contract

    def resolve(
        self,
        tenant: str,
        *,
        bundle: str | None = None,
        selectors: list[str] | None = None,
    ) -> dict[str, Any]:
        body: dict[str, Any] = {"tenant": tenant}
        if bundle is not None:
            body["bundle"] = bundle
        elif selectors is not None:
            body["selectors"] = selectors
        return self.json("POST", "/v1/resolve", body)

    def list_skills(self, tenant: str, q: str | None = None) -> dict[str, Any]:
        query: dict[str, str] = {"tenant": tenant}
        if q:
            query["q"] = q
        return self.json("GET", "/v1/skills?" + urllib.parse.urlencode(query))

    @staticmethod
    def skill_path(tenant: str, name: str) -> str:
        return (
            f"/v1/skills/{urllib.parse.quote(tenant, safe='')}/{urllib.parse.quote(name, safe='')}"
        )

    def file_url(self, tenant: str, name: str, version: str, path: str) -> str:
        base = self.skill_path(tenant, name)
        return (
            f"{base}/versions/{urllib.parse.quote(version, safe='')}/files/"
            f"{urllib.parse.quote(path, safe='/')}"
        )
