"""Pick a structured reducer for an already-captured command string.

This is the reduction half of rtk's approach: it names *which* reducer applies but
never rewrites the command, because ctx runs a shell string in a persistent session
and a silently substituted command is a behaviour change. A compound command (pipes,
``&&``, redirects, substitutions) is left to the generic path: its output is not from
a single recognisable tool.
"""

from __future__ import annotations

import shlex

#: A token made only of these means the shell is composing commands, not running one.
_SHELL_PUNCT = frozenset("|&;<>()")

#: Prefixes that wrap the real command; the tool is the first word after them.
_WRAPPERS = frozenset({"sudo", "env", "time", "nohup", "command"})


def tokens(command: str) -> list[str] | None:
    """Split ``command`` for tool detection, or ``None`` when it is compound/unparseable."""
    if "$(" in command or "`" in command:
        return None
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        words = list(lexer)
    except ValueError:
        return None
    if any(word and set(word) <= _SHELL_PUNCT for word in words):
        return None
    return words


def _tool(words: list[str]) -> str:
    for index, word in enumerate(words):
        if index == 0 and word in _WRAPPERS:
            continue
        return word.rsplit("/", 1)[-1]
    return ""


def choose(command: str) -> str | None:
    """The reducer key for ``command`` (see :data:`reducers.REDUCERS`), or ``None``."""
    words = tokens(command)
    if not words:
        return None
    tool = _tool(words)
    rest = words[1:]
    sub = rest[0] if rest else ""

    if tool in ("pytest", "py.test"):
        return "pytest"
    if tool in ("python", "python3") and rest[:2] == ["-m", "pytest"]:
        return "pytest"
    if tool == "cargo" and sub in ("test", "nextest", "build", "check", "clippy", "run"):
        return "cargo_test"
    if tool in ("npm", "pnpm", "yarn", "bun") and sub in ("test", "run"):
        return "npm_test"
    if tool == "go" and sub == "test":
        return "go_test"
    if tool == "ruff" and sub == "check":
        return "ruff"
    if tool == "mypy":
        return "mypy"
    if tool in ("pip", "pip3") and sub == "install":
        return "install"
    if tool in ("npm", "pnpm", "yarn", "bun") and sub in ("install", "i", "add"):
        return "install"
    if tool == "docker" and sub == "ps":
        return "table"
    if tool in ("kubectl", "oc") and sub == "get":
        return "table"
    if tool == "tree":
        return "tree"
    if tool in ("ls", "exa", "eza"):
        return "ls"
    if tool in ("rg", "ripgrep", "grep", "ag"):
        return "search"
    if tool == "git":
        return _choose_git(sub)
    return None


def _choose_git(sub: str) -> str | None:
    if sub == "status":
        return "git_status"
    if sub == "diff":
        return "git_diff"
    if sub in ("log", "shortlog"):
        return "git_log"
    if sub == "fetch":
        return "git_fetch"
    return None
