#!/usr/bin/env python3
"""Cross-framework smoke: fetch a bundle/skills as HTTP assets, load with deepagents.

Downloads a bundle archive (or every current skill's archive) from the Lyrebird
HTTP API — no MCP server and no Lyrebird CLI — extracts it to a directory, and
asks Kingfisher's deepagents-backed skill registry to list what it finds there.

Usage:
    uv run python scripts/cross_framework_smoke.py --bundle dev-skills
    uv run python scripts/cross_framework_smoke.py --all
    uv run python scripts/cross_framework_smoke.py --bundle dev-skills \\
        --kingfisher-python ~/_repository/kingfisher/.venv/bin/python

Environment: LYREBIRD_URL, LYREBIRD_TENANT, KINGFISHER_PYTHON.
"""

from __future__ import annotations

import argparse
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

KINGFISHER_CHECK = """
import json, sys
from pathlib import Path
from kingfisher.core.definitions.skills.catalogue import LocalSkillRepository
from kingfisher.core.definitions.skills import registry

reg = registry.read(LocalSkillRepository(Path(sys.argv[1])))
print(json.dumps({
    "names": list(reg.names),
    "unloadable": list(reg.unloadable),
    "misfiled": [list(item) for item in reg.misfiled],
    "offered": {
        key: {"path": skill.path, "description": skill.description}
        for key, skill in reg.offered.items()
    },
}))
"""


class SmokeError(Exception):
    pass


def _request(url: str, *, body: dict[str, Any] | None = None) -> bytes:
    data = None
    headers = {"Accept": "*/*"}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(  # noqa: S310 - URL comes from the local --url flag
        url, data=data, headers=headers, method="POST" if body is not None else "GET"
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
            return response.read()
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise SmokeError(f"{exc.code} from {url}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        raise SmokeError(
            f"Lyrebird daemon not reachable at {url} — run `lyre serve` ({reason})"
        ) from exc


def _request_json(url: str, *, body: dict[str, Any] | None = None) -> dict[str, Any]:
    raw = _request(url, body=body)
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise SmokeError(f"invalid JSON from {url}") from exc
    if not isinstance(parsed, dict):
        raise SmokeError(f"expected a JSON object from {url}")
    return parsed


def _extract_tar_gz(data: bytes, target: Path) -> None:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        archive.extractall(path=target, filter="data")


def _fetch(
    base_url: str, tenant: str, bundle: str | None
) -> tuple[dict[str, dict[str, Any]], bytes]:
    if bundle is not None:
        resolved = _request_json(
            base_url + "/v1/resolve", body={"tenant": tenant, "bundle": bundle}
        )
        expected = {s["name"]: s for s in resolved.get("skills", [])}
        if not expected:
            raise SmokeError(f"bundle {tenant}/{bundle} resolved to no skills")
        archive = _request(f"{base_url}/v1/bundles/{tenant}/{bundle}/archive")
        return expected, archive

    resolved = _request_json(base_url + "/v1/resolve", body={"tenant": tenant})
    expected = {s["name"]: s for s in resolved.get("skills", [])}
    if not expected:
        raise SmokeError(f"tenant {tenant} has no current skills")
    return expected, b""


def _verify_with_kingfisher(python: str, target: Path, expected: dict[str, dict[str, Any]]) -> None:
    if not Path(python).expanduser().is_file():
        raise SmokeError(
            f"Kingfisher python not found at {python}; pass --kingfisher-python "
            "(or set KINGFISHER_PYTHON)"
        )
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [str(Path(python).expanduser()), "-c", KINGFISHER_CHECK, str(target)],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise SmokeError(
            "Kingfisher/deepagents skill registry failed:\n"
            f"{result.stderr.strip() or result.stdout.strip()}"
        )
    try:
        loaded = json.loads(result.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError) as exc:
        raise SmokeError(f"could not parse Kingfisher output:\n{result.stdout}") from exc

    names = set(loaded.get("names", []))
    if names != set(expected):
        raise SmokeError(f"deepagents offered {sorted(names)}, expected {sorted(expected)}")
    if loaded.get("unloadable"):
        raise SmokeError(f"deepagents could not load: {loaded['unloadable']}")
    if loaded.get("misfiled"):
        raise SmokeError(f"deepagents misfiled skills: {loaded['misfiled']}")
    offered = loaded.get("offered", {})
    for key, skill in offered.items():
        name = key.split("::", 1)[-1]
        want = expected.get(name)
        if want is None:
            raise SmokeError(f"deepagents offered unexpected skill {name!r}")
        if skill.get("description") != want.get("description"):
            raise SmokeError(f"description mismatch for {name}: {skill.get('description')!r}")
        if skill.get("path") != f"/{name}/SKILL.md":
            raise SmokeError(f"unexpected path for {name}: {skill.get('path')!r}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default=os.environ.get("LYREBIRD_URL", "http://127.0.0.1:8788"))
    parser.add_argument("--tenant", default=os.environ.get("LYREBIRD_TENANT", "local"))
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--bundle", default=None, help="bundle name to fetch as one archive")
    mode.add_argument("--all", action="store_true", help="fetch every current skill's archive")
    parser.add_argument(
        "--into",
        default=None,
        help="directory to extract into (default: a temporary directory, removed afterwards)",
    )
    parser.add_argument(
        "--kingfisher-python",
        default=os.environ.get("KINGFISHER_PYTHON", "~/_repository/kingfisher/.venv/bin/python"),
        help="python interpreter whose venv has kingfisher + deepagents installed",
    )
    args = parser.parse_args(argv)

    base_url = args.url.rstrip("/")
    tenant = args.tenant
    try:
        expected, bundle_archive = _fetch(base_url, tenant, args.bundle)
        if args.into is not None:
            target = Path(args.into).expanduser()
            target.mkdir(parents=True, exist_ok=True)
            cleanup = False
        else:
            temp = tempfile.TemporaryDirectory(prefix="lyrebird-smoke-")
            target = Path(temp.name)
            cleanup = True
        try:
            if args.bundle is not None:
                _extract_tar_gz(bundle_archive, target)
            else:
                for name in sorted(expected):
                    entry = expected[name]
                    archive = _request(base_url + entry["archive_url"])
                    _extract_tar_gz(archive, target)
            for name in sorted(expected):
                skill_md = target / name / "SKILL.md"
                if not skill_md.is_file():
                    raise SmokeError(f"archive did not produce {skill_md}")
            _verify_with_kingfisher(args.kingfisher_python, target, expected)
            label = (
                f"bundle {tenant}/{args.bundle}"
                if args.bundle is not None
                else f"all current skills in {tenant}"
            )
            print(
                f"ok: {label} fetched over HTTP ({len(expected)} skills) and loaded by "
                f"Kingfisher/deepagents: {', '.join(sorted(expected))}"
            )
            if args.into is not None:
                print(f"extracted into {target}")
            return 0
        finally:
            if cleanup:
                temp.cleanup()
    except SmokeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
