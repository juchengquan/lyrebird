"""The `lyre` command-line interface — a thin HTTP client of the daemon."""

from __future__ import annotations

import argparse
import base64
import ipaddress
import json
import os
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from . import __version__, launchd
from .client import Client
from .config import load_config
from .errors import LyrebirdError
from .pull import pull
from .skillmd import parse_frontmatter


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False))


def _split_skill_ref(ref: str, default_tenant: str) -> tuple[str, str]:
    if "/" in ref:
        tenant, name = ref.split("/", 1)
        if not tenant or not name or "/" in name:
            raise LyrebirdError("invalid_selector", f"invalid skill reference {ref!r}", 422)
        return tenant, name
    if not ref:
        raise LyrebirdError("invalid_selector", "skill reference must not be empty", 422)
    return default_tenant, ref


def _split_version_ref(ref: str, default_tenant: str) -> tuple[str, str, str]:
    if "@" not in ref:
        raise LyrebirdError("invalid_selector", f"expected <skill>@<version>, got {ref!r}", 422)
    skill_part, version = ref.rsplit("@", 1)
    if not version:
        raise LyrebirdError("invalid_selector", f"missing version in {ref!r}", 422)
    tenant, name = _split_skill_ref(skill_part, default_tenant)
    return tenant, name, version


def _is_loopback_host(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _read_skill_dir(directory: Path) -> tuple[str, list[dict[str, str]]]:
    if not directory.is_dir():
        raise LyrebirdError("invalid_skill", f"{directory} is not a directory", 422)
    files: list[dict[str, str]] = []
    for root, dirs, filenames in os.walk(directory, followlinks=False):
        dirs.sort()
        filenames.sort()
        for d in list(dirs):
            candidate = Path(root) / d
            if candidate.is_symlink():
                raise LyrebirdError("invalid_skill", f"symlinks are not allowed: {candidate}", 422)
        for fn in filenames:
            path = Path(root) / fn
            if path.is_symlink():
                raise LyrebirdError("invalid_skill", f"symlinks are not allowed: {path}", 422)
            rel = path.relative_to(directory).as_posix()
            try:
                content = path.read_bytes()
            except OSError as exc:
                raise LyrebirdError("invalid_skill", f"cannot read {path}: {exc}", 422) from exc
            files.append({"path": rel, "content_base64": base64.b64encode(content).decode("ascii")})
    skill_md = next(
        (base64.b64decode(item["content_base64"]) for item in files if item["path"] == "SKILL.md"),
        None,
    )
    if skill_md is None:
        raise LyrebirdError("invalid_skill", "SKILL.md is required at the skill root", 422)
    try:
        frontmatter = parse_frontmatter(skill_md)
    except ValueError as exc:
        raise LyrebirdError("invalid_skill", str(exc), 422) from exc
    return str(frontmatter["name"]), files


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lyre",
        description="Lyrebird — a local skills registry and runtime resolution service",
    )
    parser.add_argument("--version", action="version", version=f"lyre {__version__}")
    parser.add_argument("--url", default=None, help="daemon URL (default from config/env)")
    parser.add_argument("--tenant", default=None, help="default tenant (default: local)")
    parser.add_argument("--config", default=None, help="path to config.toml")

    sub = parser.add_subparsers(dest="command", required=True)

    # serve
    p_serve = sub.add_parser("serve", help="run the local daemon in the foreground")
    p_serve.add_argument("--host", "--bind", dest="host", default=None)
    p_serve.add_argument("--port", type=int, default=None)
    p_serve.add_argument("--data-dir", default=None)
    p_serve.add_argument("--tenant", default=None)
    p_serve.add_argument(
        "--unsafe-no-auth",
        action="store_true",
        help="allow binding a non-loopback host without authentication",
    )

    # publish
    p_publish = sub.add_parser("publish", help="publish a skill directory as a new version")
    p_publish.add_argument("directory")
    p_publish.add_argument("--version", dest="skill_version", required=True)
    p_publish.add_argument("--tenant", default=None)

    # list
    p_list = sub.add_parser("list", help="list/search skills")
    p_list.add_argument("--q", default=None)
    p_list.add_argument("--tenant", default=None)

    # show
    p_show = sub.add_parser("show", help="show a skill summary or a version manifest")
    p_show.add_argument("skill")
    p_show.add_argument("--version", dest="skill_version", default=None)
    p_show.add_argument("--tenant", default=None)

    # channel
    p_channel = sub.add_parser("channel", help="manage named channels")
    channel_sub = p_channel.add_subparsers(dest="channel_action", required=True)
    p_channel_set = channel_sub.add_parser("set", help="point a channel at a version")
    p_channel_set.add_argument("skill")
    p_channel_set.add_argument("channel")
    p_channel_set.add_argument("version")
    p_channel_set.add_argument("--tenant", default=None)
    p_channel_rm = channel_sub.add_parser("remove", help="delete a named channel")
    p_channel_rm.add_argument("skill")
    p_channel_rm.add_argument("channel")
    p_channel_rm.add_argument("--tenant", default=None)

    # yank / unyank
    p_yank = sub.add_parser("yank", help="yank a version from channels and latest")
    p_yank.add_argument("skill_version")
    p_yank.add_argument("--tenant", default=None)
    p_unyank = sub.add_parser("unyank", help="un-yank a version")
    p_unyank.add_argument("skill_version")
    p_unyank.add_argument("--tenant", default=None)

    # bundle
    p_bundle = sub.add_parser("bundle", help="manage bundles")
    bundle_sub = p_bundle.add_subparsers(dest="bundle_action", required=True)
    p_bundle_create = bundle_sub.add_parser("create", help="create a bundle")
    p_bundle_create.add_argument("name")
    p_bundle_create.add_argument("--tenant", default=None)
    p_bundle_list = bundle_sub.add_parser("list", help="list bundles")
    p_bundle_list.add_argument("--tenant", default=None)
    p_bundle_show = bundle_sub.add_parser("show", help="show a bundle")
    p_bundle_show.add_argument("name")
    p_bundle_show.add_argument("--tenant", default=None)
    p_bundle_add = bundle_sub.add_parser("add", help="add/replace a pin in a bundle")
    p_bundle_add.add_argument("bundle")
    p_bundle_add.add_argument("skill")
    p_bundle_add.add_argument("--tenant", default=None)
    p_bundle_remove = bundle_sub.add_parser("remove", help="remove a pin from a bundle")
    p_bundle_remove.add_argument("bundle")
    p_bundle_remove.add_argument("skill")
    p_bundle_remove.add_argument("--tenant", default=None)

    # resolve
    p_resolve = sub.add_parser("resolve", help="resolve a bundle, selectors, or all")
    p_resolve.add_argument("--all", action="store_true")
    p_resolve.add_argument("--bundle", default=None)
    p_resolve.add_argument("selectors", nargs="*")
    p_resolve.add_argument("--tenant", default=None)

    # pull
    p_pull = sub.add_parser("pull", help="render skills into a directory with a lockfile")
    p_pull.add_argument("bundle", nargs="?", default=None)
    p_pull.add_argument("--all", action="store_true")
    p_pull.add_argument(
        "--selector",
        action="append",
        dest="selectors",
        default=None,
        help="skill selector to pull (repeatable)",
    )
    p_pull.add_argument("--into", required=True)
    p_pull.add_argument("--force", action="store_true")
    p_pull.add_argument("--tenant", default=None)

    # mcp
    sub.add_parser("mcp", help="run the stdio MCP server (spawned by an MCP host)")

    # service
    p_service = sub.add_parser("service", help="manage the launchd agent local.lyrebird")
    service_sub = p_service.add_subparsers(dest="service_action", required=True)
    service_sub.add_parser("install", help="install and bootstrap the launchd agent")
    service_sub.add_parser("uninstall", help="boot out and remove the launchd agent")
    service_sub.add_parser("status", help="show plist, launchd and daemon health")

    return parser


def _cmd_serve(args: argparse.Namespace, cfg: Any) -> int:
    host = args.host or cfg.host
    port = args.port if args.port is not None else cfg.port
    data_dir = Path(args.data_dir).expanduser() if args.data_dir else cfg.data_dir
    tenant = args.tenant or cfg.tenant
    if not _is_loopback_host(host) and not args.unsafe_no_auth:
        print(
            f"error: refusing to bind non-loopback host {host!r} without auth; "
            "pass --unsafe-no-auth to override",
            file=sys.stderr,
        )
        return 2
    if not _is_loopback_host(host):
        print(
            f"WARNING: binding {host} with no authentication (--unsafe-no-auth) — anyone who "
            "can reach this port can read and publish skills",
            file=sys.stderr,
        )
    import uvicorn

    from .api import create_app

    app = create_app(config=cfg, data_dir=data_dir, default_tenant=tenant)
    uvicorn.run(app, host=host, port=port)
    return 0


def _dispatch(args: argparse.Namespace, client: Client, base_url: str, tenant: str) -> int:
    command = args.command

    if command == "publish":
        name, files = _read_skill_dir(Path(args.directory).expanduser())
        body = {"version": args.skill_version, "files": files}
        manifest = client.json("POST", Client.skill_path(tenant, name) + "/versions", body)
        print(f"published {manifest['id']}@{manifest['version']} ({manifest['digest']})")
        return 0

    if command == "list":
        result = client.list_skills(tenant, q=args.q)
        skills = result.get("skills", [])
        if not skills:
            print("no skills")
            return 0
        for skill in skills:
            print(f"{skill['id']}@{skill['latest'] or '-'}  {skill['description']}")
        return 0

    if command == "show":
        skill_tenant, name = _split_skill_ref(args.skill, tenant)
        base = Client.skill_path(skill_tenant, name)
        if args.skill_version:
            data = client.json(
                "GET", f"{base}/versions/{urllib.parse.quote(args.skill_version, safe='')}"
            )
        else:
            data = client.json("GET", base)
        _print_json(data)
        return 0

    if command == "channel":
        skill_tenant, name = _split_skill_ref(args.skill, tenant)
        base = Client.skill_path(skill_tenant, name)
        channel = urllib.parse.quote(args.channel, safe="")
        if args.channel_action == "set":
            _print_json(client.json("PUT", f"{base}/channels/{channel}", {"version": args.version}))
        else:
            _print_json(client.json("DELETE", f"{base}/channels/{channel}"))
        return 0

    if command in ("yank", "unyank"):
        skill_tenant, name, version = _split_version_ref(args.skill_version, tenant)
        base = Client.skill_path(skill_tenant, name)
        version_part = urllib.parse.quote(version, safe="")
        _print_json(client.json("POST", f"{base}/versions/{version_part}/{command}", {}))
        return 0

    if command == "bundle":
        action = args.bundle_action
        if action == "create":
            _print_json(client.json("POST", f"/v1/bundles/{tenant}/{args.name}"))
        elif action == "list":
            query = urllib.parse.urlencode({"tenant": tenant})
            _print_json(client.json("GET", f"/v1/bundles?{query}"))
        elif action == "show":
            _print_json(client.json("GET", f"/v1/bundles/{tenant}/{args.name}"))
        elif action == "add":
            skill_part, has_at, pin_version = args.skill.partition("@")
            skill_tenant, name = _split_skill_ref(skill_part, tenant)
            if skill_tenant != tenant:
                raise LyrebirdError(
                    "invalid_request",
                    "v1 bundles can only pin skills in the same tenant",
                    422,
                )
            if has_at and not pin_version:
                raise LyrebirdError("invalid_selector", "missing version after @", 422)
            body = {"version": pin_version if has_at else "latest"}
            _print_json(
                client.json(
                    "PUT",
                    f"/v1/bundles/{tenant}/{args.bundle}/pins/{urllib.parse.quote(name, safe='')}",
                    body,
                )
            )
        elif action == "remove":
            skill_tenant, name = _split_skill_ref(args.skill, tenant)
            if skill_tenant != tenant:
                raise LyrebirdError(
                    "invalid_request",
                    "v1 bundles can only pin skills in the same tenant",
                    422,
                )
            _print_json(
                client.json(
                    "DELETE",
                    f"/v1/bundles/{tenant}/{args.bundle}/pins/{urllib.parse.quote(name, safe='')}",
                )
            )
        return 0

    if command == "resolve":
        if args.bundle is not None:
            if args.all or args.selectors:
                raise LyrebirdError(
                    "invalid_request", "pass a bundle, --all, or selectors — not several", 422
                )
            body: dict[str, Any] = {"tenant": tenant, "bundle": args.bundle}
        elif args.selectors:
            if args.all:
                raise LyrebirdError("invalid_request", "pass selectors or --all, not both", 422)
            body = {"tenant": tenant, "selectors": args.selectors}
        else:
            body = {"tenant": tenant}
        _print_json(client.json("POST", "/v1/resolve", body))
        return 0

    if command == "pull":
        modes = sum([args.bundle is not None, bool(args.all), args.selectors is not None])
        if modes > 1:
            raise LyrebirdError(
                "invalid_request",
                "pass a bundle, --all, or --selector — not several",
                422,
            )
        if modes == 0:
            raise LyrebirdError("invalid_request", "pass a bundle name, --all, or --selector", 422)
        result = pull(
            client,
            tenant=tenant,
            bundle=args.bundle,
            target=Path(args.into),
            selectors=args.selectors,
            force=args.force,
        )
        print(
            f"pulled {result['skills']} skills, {result['files']} files "
            f"({result['pruned']} pruned) into {result['target']}"
        )
        return 0

    if command == "mcp":
        from .mcp_server import run_mcp_server

        run_mcp_server(url=base_url, tenant=tenant)
        return 0

    if command == "service":
        action = args.service_action
        if action == "install":
            path = launchd.install()
            print(f"installed {path}; logs in {launchd.log_dir(Path.home())}")
            return 0
        if action == "uninstall":
            path = launchd.uninstall()
            print(f"removed {launchd.LABEL} ({path})")
            return 0
        path = launchd.plist_path(Path.home())
        lines = [
            f"plist: {path} ({'present' if path.exists() else 'missing'})",
            f"launchd: {'loaded' if launchd.is_loaded() else 'not loaded'}",
        ]
        try:
            health = client.json("GET", "/health")
            if not isinstance(health, dict) or "version" not in health or "db" not in health:
                lines.append(
                    f"daemon: unexpected service at {base_url} (not Lyrebird); "
                    "is the port taken by another app?"
                )
            else:
                lines.append(
                    f"daemon: {health.get('status')} at {base_url} "
                    f"(version {health.get('version')}, db {health.get('db')})"
                )
        except LyrebirdError as exc:
            lines.append(f"daemon: unreachable at {base_url}: {exc.message}")
        print("\n".join(lines))
        return 0

    raise LyrebirdError("invalid_request", f"unknown command {command!r}", 422)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        cfg = load_config(Path(args.config) if args.config else None)
    except ValueError as exc:
        print(f"error: config: {exc}", file=sys.stderr)
        return 2

    try:
        if args.command == "serve":
            return _cmd_serve(args, cfg)
        base_url = (args.url or cfg.server_url).rstrip("/")
        tenant = args.tenant or cfg.tenant
        client = Client(base_url)
        return _dispatch(args, client, base_url, tenant)
    except LyrebirdError as exc:
        print(f"error: {exc.code}: {exc.message}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
