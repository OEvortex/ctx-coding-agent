"""``vx plugin`` — manage plugin folders, sources and switches.

list [--json]                 what is installed and whether each is on
install <source>              dir:<path> | git:<url>[@ref] | pypi:<name>
remove <name|source>          remove an installed plugin folder
on <name...> / off <name...>  switch discovered plugins
new <folder> [...]            scaffold a plugin folder
check [<folder>] [--json]     validate a plugin the way loading would
test <folder>                 load a plugin on its own
sources [--json]              every recorded install source
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from ctx.plugins.check import check_json, check_plugin, has_errors
from ctx.plugins.manager import PluginManager
from ctx.plugins.scaffold import new_plugin
from ctx.plugins.testkit import test_plugin


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vx plugin", description="Install, switch and scaffold ctx plugins."
    )
    parser.add_argument(
        "--profile",
        default="default",
        help="plugin profile the store belongs to (default: default)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    listing = sub.add_parser("list", help="list installed and discovered plugins")
    listing.add_argument("--json", action="store_true", dest="as_json")

    install = sub.add_parser("install", help="install a plugin source")
    install.add_argument("source", help="dir:<path>, git:<url>[@ref], or pypi:<name>")

    remove = sub.add_parser("remove", help="remove an installed plugin")
    remove.add_argument("target", help="plugin name or source")

    switch = sub.add_parser("on", help="switch plugins on")
    switch.add_argument("names", nargs="+")
    off = sub.add_parser("off", help="switch plugins off")
    off.add_argument("names", nargs="+")

    new = sub.add_parser("new", help="scaffold a plugin folder")
    new.add_argument("folder")
    new.add_argument("--name", default=None)
    new.add_argument("--description", default="")
    new.add_argument("--title", default=None)

    check = sub.add_parser("check", help="validate a plugin folder")
    check.add_argument("folder", nargs="?", default=".")
    check.add_argument("--json", action="store_true", dest="as_json")

    test = sub.add_parser("test", help="load a plugin folder on its own")
    test.add_argument("folder")

    sources = sub.add_parser("sources", help="every recorded install source")
    sources.add_argument("--json", action="store_true", dest="as_json")

    return parser


def _manager(profile: str) -> PluginManager:
    return PluginManager(profile, cwd=Path.cwd())


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    manager = _manager(args.profile)

    if args.command == "list":
        return _list(manager, as_json=args.as_json)
    if args.command == "install":
        return _install(manager, args.source)
    if args.command == "remove":
        return _remove(manager, args.target)
    if args.command in ("on", "off"):
        return _switch(manager, args.names, enabled=args.command == "on")
    if args.command == "new":
        return _new(args)
    if args.command == "check":
        return _check(args.folder, as_json=args.as_json)
    if args.command == "test":
        return _test(args.folder)
    if args.command == "sources":
        return _sources(manager, as_json=args.as_json)
    return 1


def _list(manager: PluginManager, *, as_json: bool) -> int:
    records = manager.listing()
    if as_json:
        print(json.dumps(records, indent=2))
        return 0
    if not records:
        print("no plugins")
        return 0
    for record in records:
        state = "on " if record["enabled"] else "off"
        version = record["version"] or "-"
        source = record["source"] or record["path"] or "-"
        print(f"{state}  {record['name']:<24} {version:<10} {source}")
    return 0


def _install(manager: PluginManager, source: str) -> int:
    result = manager.install(source)
    print(result.message)
    return 0 if result.ok else 1


def _remove(manager: PluginManager, target: str) -> int:
    record = manager.store.get(target)
    source = record.source if record and record.source else target
    result = manager.remove(source)
    if result.ok:
        manager.store.remove(target)
    print(result.message)
    return 0 if result.ok else 1


def _switch(manager: PluginManager, names: list[str], *, enabled: bool) -> int:
    if enabled:
        manager.enable(*names)
    else:
        manager.disable(*names)
    verb = "on" if enabled else "off"
    for name in names:
        print(f"turned {verb} {name}")
    return 0


def _new(args: argparse.Namespace) -> int:
    try:
        directory = new_plugin(
            args.folder, name=args.name, description=args.description, title=args.title
        )
    except (OSError, ValueError) as exc:
        print(f"vx plugin new: {exc}", file=sys.stderr)
        return 1
    print(f"created {directory}")
    return 0


def _check(folder: str, *, as_json: bool) -> int:
    findings = check_plugin(folder)
    if as_json:
        print(check_json(findings))
    else:
        for finding in findings:
            print(f"{finding.level:<7} {finding.path}: {finding.text}")
    return 1 if has_errors(findings) else 0


def _test(folder: str) -> int:
    result = test_plugin(folder)
    try:
        for problem in result.discovery.problems:
            print(f"problem {problem.path}: {problem.text}")
        for failure in result.failures:
            print(f"failed  {failure.row_id}: {failure.error}")
        if result.discovery.problems or result.failures:
            return 1
        print(f"ok: {folder}")
        return 0
    finally:
        result.close()


def _sources(manager: PluginManager, *, as_json: bool) -> int:
    records: list[dict[str, Any]] = [
        {
            "name": record.name,
            "source": record.source,
            "version": record.version,
            "enabled": record.enabled,
            "path": record.path,
        }
        for record in manager.store.records().values()
    ]
    if as_json:
        print(json.dumps(records, indent=2))
        return 0
    if not records:
        print("no installed sources")
        return 0
    for record in records:
        print(f"{record['name']:<24} {record['version'] or '-':<10} {record['source'] or '-'}")
    return 0


__all__ = ["build_parser", "main"]
