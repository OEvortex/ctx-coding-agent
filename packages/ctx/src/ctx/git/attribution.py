"""Commit attribution as a git trailer, the way the major coding agents do it.

Two attribution models exist:

* **bot identity** -- rewrite ``GIT_AUTHOR_*``/``GIT_COMMITTER_*`` so the agent
  *is* the committer (Copilot's coding agent, Devin, a GitHub App);
* **trailer** -- leave the human as author and append a ``Co-Authored-By:``
  trailer to the message (Claude Code, Cursor, Copilot in the editor, aider).
  GitHub renders it as a co-author, ``git log --grep`` finds it, and no
  account or token is involved.

This module is the trailer model. Its injection point is a ``commit-msg``
hook because an agent runs arbitrary ``git commit`` command lines -- a hook is
the only place that sees every one of them, including commits made by scripts.
An existing hook is preserved as ``commit-msg.pre-ctx`` and chained.
"""

from __future__ import annotations

import logging
import shlex
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

#: What the agent signs commits with by default; override per repo with
#: ``vx attribution install --trailer``.
#:
#: The address uses GitHub's noreply domain on purpose: ctx owns no mail
#: domain, and inventing one (``@ctx.dev``) would claim an address nobody can
#: receive. GitHub renders an unknown identity as a ghost co-author, exactly
#: like Claude Code's ``noreply@anthropic.com``. Swap in a real address once
#: the project has one.
DEFAULT_TRAILER = "Co-Authored-By: ctx-agent <ctx-agent@users.noreply.github.com>"

#: Marks a hook as ours, so installs update instead of chaining ourselves.
_MARKER = "managed by ctx attribution"
_BACKUP_NAME = "commit-msg.pre-ctx"


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=15
    )
    if done.returncode != 0:
        raise RuntimeError(done.stderr.strip() or f"git {' '.join(args)} failed")
    return done.stdout.strip()


def repo_root(repo: Path | None = None) -> Path:
    return Path(_git(repo or Path.cwd(), "rev-parse", "--show-toplevel"))


def hooks_dir(repo: Path) -> Path:
    """The repo's hooks directory (worktrees move it out of ``.git``)."""
    path = Path(_git(repo, "rev-parse", "--git-path", "hooks"))
    return path if path.is_absolute() else (repo / path).resolve()


def hook_path(repo: Path) -> Path:
    return hooks_dir(repo) / "commit-msg"


def is_managed(path: Path) -> bool:
    """True when ``path`` is a hook this module wrote."""
    try:
        return _MARKER in path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def append_trailer(message: str, trailer: str = DEFAULT_TRAILER) -> str:
    """``message`` with ``trailer`` once, as its own trailing paragraph.

    Git only reads a trailer when it is the last paragraph and every line in
    it is a trailer, so the trailer is appended after a blank line.
    """
    wanted = trailer.strip().lower()
    if any(line.strip().lower() == wanted for line in message.splitlines()):
        return message
    body = message.rstrip()
    return f"{body}\n\n{trailer}\n" if body else f"{trailer}\n"


def default_trailer() -> str:
    """The trailer to sign with.

    A configured GitHub App wins: its ``slug[bot]`` identity links a real
    account instead of a placeholder. Anything else -- no App, bot commits
    turned off, no network for the bot id -- falls back to the static line.
    """
    try:
        from ctx.git.gh_app import GitHubAppConfig, committer_identity

        cfg = GitHubAppConfig.load()
        if cfg is not None and cfg.commit_as_bot:
            name, email, _bot_id = committer_identity(cfg)
            return f"Co-Authored-By: {name} <{email}>"
    except Exception:  # noqa: BLE001 - attribution must never fail the caller
        logger.debug("GitHub App identity unavailable for the trailer", exc_info=True)
    return DEFAULT_TRAILER


def _script(trailer: str) -> str:
    return f"""#!/bin/sh
# {_MARKER} -- edit with `vx attribution`
msg="$1"
hook_dir=$(dirname "$0")
if [ -x "$hook_dir/{_BACKUP_NAME}" ]; then
    "$hook_dir/{_BACKUP_NAME}" "$msg" || exit $?
fi
if [ "${{CTX_ATTRIBUTION:-1}}" = "0" ]; then
    exit 0
fi
# The default --if-exists action (addIfDifferent) keeps a trailer already
# in the message from being added twice; `add` would duplicate it.
git interpret-trailers --in-place --trailer {shlex.quote(trailer)} "$msg"
"""


def install_hook(repo: Path | None = None, trailer: str = DEFAULT_TRAILER) -> Path:
    """Install (or update) the managed ``commit-msg`` hook; returns its path.

    A foreign hook is moved to ``commit-msg.pre-ctx`` first and stays in the
    chain -- installing attribution must not silently disable someone's
    existing hook.
    """
    root = repo_root(repo)
    hooks = hooks_dir(root)
    hooks.mkdir(parents=True, exist_ok=True)
    hook = hooks / "commit-msg"
    backup = hooks / _BACKUP_NAME
    if hook.exists() and not is_managed(hook):
        if backup.exists():
            raise RuntimeError(
                f"{hook} is not ours and {backup} already exists; clean up one of them first"
            )
        hook.rename(backup)
    content = _script(trailer)
    # Startup calls this every session; only touch the file when it changed.
    if not hook.exists() or hook.read_text(encoding="utf-8", errors="replace") != content:
        hook.write_text(content, encoding="utf-8")
    hook.chmod(0o755)
    return hook


def remove_hook(repo: Path | None = None) -> bool:
    """Remove the managed hook (and restore a chained one); True if removed."""
    root = repo_root(repo)
    hook = hook_path(root)
    backup = hook.parent / _BACKUP_NAME
    removed = False
    if hook.exists() and is_managed(hook):
        hook.unlink()
        removed = True
    if backup.exists():
        backup.rename(hook)
    return removed


def hook_status(repo: Path | None = None) -> str:
    """A short human-readable state for the CLI."""
    root = repo_root(repo)
    hook = hook_path(root)
    if not hook.exists():
        return "not installed"
    if is_managed(hook):
        return "installed"
    return "a non-ctx commit-msg hook is present (install will chain it)"


__all__ = [
    "DEFAULT_TRAILER",
    "append_trailer",
    "default_trailer",
    "hook_path",
    "hook_status",
    "hooks_dir",
    "install_hook",
    "is_managed",
    "remove_hook",
    "repo_root",
]
