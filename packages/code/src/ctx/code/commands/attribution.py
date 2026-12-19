from __future__ import annotations

import argparse
from pathlib import Path


def apply_preference(enabled: bool | None = None) -> str:
    """Sync the cwd repo's hook with the /settings toggle (default: install).

    Returns ``""`` on success and a message otherwise. Never raises: this runs
    on every startup, and a non-repo or a foreign hook must not block boot.
    """
    from ctx.code import prefs
    from ctx.git import attribution

    wanted = prefs.attribution_enabled() if enabled is None else enabled
    try:
        if wanted:
            attribution.install_hook()
        else:
            attribution.remove_hook()
    except Exception as exc:  # noqa: BLE001
        return str(exc)
    return ""


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vx attribution", description="Mark agent commits with a Co-Authored-By trailer."
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name, help_text in (
        ("status", "show whether this repo's commit-msg hook is installed"),
        ("install", "install or update the managed commit-msg hook"),
        ("remove", "remove it (and restore a chained hook)"),
    ):
        cmd = sub.add_parser(name, help=help_text)
        cmd.add_argument("--path", default="", help="repo path (default: cwd)")
        if name == "install":
            cmd.add_argument(
                "--trailer",
                default="",
                help=(
                    "trailer line to append "
                    "(default: ctx-agent <ctx-agent@users.noreply.github.com>)"
                ),
            )
    return parser


def _repo(args: argparse.Namespace) -> Path | None:
    return Path(args.path).expanduser() if args.path else None


def main(argv: list[str] | None = None) -> int:
    from ctx.git import attribution

    args = build_parser().parse_args(argv)
    try:
        if args.command == "status":
            print(f"attribution: {attribution.hook_status(_repo(args))}")
            print(f"hook: {attribution.hook_path(attribution.repo_root(_repo(args)))}")
            return 0
        if args.command == "remove":
            removed = attribution.remove_hook(_repo(args))
            print("attribution hook removed" if removed else "attribution hook was not installed")
            return 0
        trailer = args.trailer or attribution.default_trailer()
        hook = attribution.install_hook(_repo(args), trailer)
    except Exception as exc:  # noqa: BLE001
        print(str(exc), file=__import__("sys").stderr)
        return 1
    print(f"attribution hook installed at {hook}")
    print(f"  trailer: {trailer}")
    return 0


__all__ = ["build_parser", "main"]
