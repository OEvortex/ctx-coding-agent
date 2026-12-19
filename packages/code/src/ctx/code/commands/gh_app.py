"""``vx gh-app`` -- GitHub App setup, status, tokens and repo push auth.

The app itself is created once in the browser (see the ``ctx-gh-app`` skill);
this command is what turns its id, slug and private key into a working local
identity:

* ``setup``           save the App ID + slug + PEM path
* ``status``          show what is configured
* ``token``           print a fresh 1h installation token (for scripts)
* ``configure-repo``  target a repo and install a refreshing push credential
"""

from __future__ import annotations

import argparse
import shlex
import shutil
import sys
from pathlib import Path


def token_command() -> str:
    """The shell command a git credential helper calls for a fresh token."""
    executable = shutil.which("vx") or shutil.which("ctx")
    if executable:
        return f"{shlex.quote(executable)} gh-app token"
    return f"{shlex.quote(sys.executable)} -m ctx.code.cli gh-app token"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="vx gh-app",
        description="GitHub App identity for bot-attributed commits and push auth.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="show the configured app and push target")

    setup = sub.add_parser("setup", help="save an existing GitHub App's id, slug and PEM")
    setup.add_argument("--app-id", required=True)
    setup.add_argument("--slug", required=True, help="the app slug (bot is `<slug>[bot]`)")
    setup.add_argument("--pem", required=True, help="path to the app's private key (.pem)")
    setup.add_argument(
        "--no-bot-commits",
        action="store_true",
        help="do not attribute commits to the bot identity",
    )

    token = sub.add_parser("token", help="print a fresh installation token")
    token.add_argument("--owner", default="")
    token.add_argument("--repo", default="")

    configure = sub.add_parser(
        "configure-repo", help="target a repo and install a refreshing push credential"
    )
    configure.add_argument("--path", default="", help="repo path (default: cwd)")
    configure.add_argument("--owner", default="")
    configure.add_argument("--repo", default="")
    return parser


def _status() -> int:
    from ctx.git import gh_app

    cfg = gh_app.GitHubAppConfig.load()
    if cfg is None:
        print("GitHub App: not configured")
        print(f"Config file: {gh_app.config_path()}")
        return 1
    print("GitHub App: configured")
    print(f"  app id:      {cfg.app_id}")
    print(f"  slug:        {cfg.app_slug}")
    print(f"  pem:         {cfg.pem_path}")
    print(f"  bot commits: {cfg.commit_as_bot}")
    target = (
        f"{cfg.push_remote_owner}/{cfg.push_remote_repo}"
        if cfg.push_remote_owner and cfg.push_remote_repo
        else "(none -- run configure-repo)"
    )
    print(f"  push target: {target}")
    return 0


def _setup(args: argparse.Namespace) -> int:
    from ctx.git import gh_app

    pem = Path(args.pem).expanduser()
    if not pem.is_file():
        print(f"no such PEM file: {pem}", file=sys.stderr)
        return 2
    cfg = gh_app.GitHubAppConfig(
        app_id=str(args.app_id),
        app_slug=args.slug,
        pem_path=str(pem),
        commit_as_bot=not args.no_bot_commits,
    )
    try:
        gh_app.make_jwt(cfg)
    except ImportError:
        print("signing needs the 'gh-app' extra: pip install 'ctx-sdk[gh-app]'", file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001
        print(f"the PEM is not a usable RSA private key: {exc}", file=sys.stderr)
        return 2
    cfg.save()
    print(f"saved GitHub App {cfg.app_slug} (id {cfg.app_id}) -> {gh_app.config_path()}")
    return 0


def _token(args: argparse.Namespace) -> int:
    from ctx.git import gh_app

    try:
        token = gh_app.token_for(args.owner, args.repo)
    except Exception as exc:  # noqa: BLE001
        print(str(exc), file=sys.stderr)
        return 1
    # Only the token on stdout: this is what the git credential helper reads.
    print(token)
    return 0


def _configure_repo(args: argparse.Namespace) -> int:
    from ctx.git import gh_app

    command = token_command()
    try:
        owner, repo = gh_app.configure_repo(
            Path(args.path).expanduser() if args.path else None,
            owner=args.owner,
            repo=args.repo,
            token_command=command,
        )
    except Exception as exc:  # noqa: BLE001
        print(str(exc), file=sys.stderr)
        return 1
    print(f"push auth configured for {owner}/{repo}")
    print(f"  credential helper: {command}")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "status":
        return _status()
    if args.command == "setup":
        return _setup(args)
    if args.command == "token":
        return _token(args)
    return _configure_repo(args)


__all__ = ["build_parser", "main", "token_command"]
