from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class Node:
    kind: str
    name: str
    start: int
    end: int
    signature: str = ""
    children: list[Node] = field(default_factory=list)


_PATTERNS: dict[str, list[tuple[re.Pattern[str], str]]] = {
    "javascript": [
        (re.compile(r"^(\s*)(?:export\s+(?:default\s+)?)?(?:abstract\s+)?class\s+(\w+)"), "class"),
        (
            re.compile(r"^(\s*)(?:export\s+(?:default\s+)?)?(?:async\s+)?function\s*\*?\s*(\w+)"),
            "function",
        ),
        (
            re.compile(
                r"^(\s*)(?:export\s+)?(?:const|let|var)\s+(\w+)\s*=\s*"
                r"(?:async\s+)?(?:\([^)]*\)|\w+)\s*=>"
            ),
            "function",
        ),
        (re.compile(r"^(\s*)(?:export\s+)?(?:const|let|var)\s+(\w+)\s*="), "const"),
        (re.compile(r"^(\s*)(?:export\s+)?interface\s+(\w+)"), "interface"),
        (re.compile(r"^(\s*)(?:export\s+)?type\s+(\w+)\s*="), "type"),
        (re.compile(r"^(\s*)(?:export\s+)?enum\s+(\w+)"), "enum"),
        (
            re.compile(
                r"^(\s*)(?:(?:public|private|protected|static|readonly|override|abstract|async)\s+)*"
                r"(?!(?:if|for|while|switch|catch|return|new|function|class|else|try|do)\b)"
                r"([a-zA-Z_$][\w$]*)\s*(?:<[^>]*>)?\s*\([^)]*\)\s*(?::[^{;]+)?\{"
            ),
            "method",
        ),
    ],
    "rust": [
        (
            re.compile(
                r"^(\s*)(?:pub(?:\([^)]*\))?\s+)?(?:async\s+|unsafe\s+|const\s+|extern\s+\"[^\"]*\"\s+)*"
                r"(?P<kind>fn|struct|enum|trait|mod|type|const|static)\s+(\w+)"
            ),
            "fn",
        ),
        (re.compile(r"^(\s*)impl(?:<[^>]*>)?\s+(?:[\w:]+\s+for\s+)?([\w:]+)"), "impl"),
    ],
    "go": [
        (re.compile(r"^(\s*)func\s+(?:\([^)]*\)\s*)?(\w+)"), "fn"),
        (re.compile(r"^(\s*)type\s+(\w+)\s+(?P<kind>struct|interface)\b"), "type"),
        (re.compile(r"^(\s*)type\s+(\w+)\b"), "type"),
        (re.compile(r"^(\s*)(?P<kind>const|var)\s+(\w+)\b"), "const"),
    ],
    "c": [
        (re.compile(r"^(\s*)(?:typedef\s+)?(?P<kind>struct|union|enum)\s+(\w+)\s*\{"), "struct"),
        (re.compile(r"^(\s*)(?:typedef\s+)?class\s+(\w+)"), "class"),
        (re.compile(r"^(\s*)namespace\s+(\w+)"), "mod"),
        (
            re.compile(
                r"^(\s*)(?:[A-Za-z_][\w:*&<>,\s]*?)\b([A-Za-z_]\w*(?:::\w+)?)\s*\([^;]*\)\s*(?:const\s*)?\{"
            ),
            "fn",
        ),
    ],
    "java": [
        (
            re.compile(r"^(\s*)(?:[\w@<>[\]]+\s+)*(?P<kind>class|interface|enum|record)\s+(\w+)"),
            "class",
        ),
        (
            re.compile(
                r"^(\s*)(?:(?:public|private|protected|static|final|abstract|synchronized|native|default)\s+)+"
                r"(?:<[^>]*>\s+)?[\w<>[\],.?]+\s+(\w+)\s*\([^;]*\)\s*(?:throws\s+[\w,\s]+)?\{"
            ),
            "method",
        ),
    ],
    "kotlin": [
        (
            re.compile(
                r"^(\s*)(?:[\w@]+\s+)*(?P<kind>class|interface|object|enum\s+class|data\s+class|sealed\s+class)\s+(\w+)"
            ),
            "class",
        ),
        (re.compile(r"^(\s*)(?:[\w@]+\s+)*fun\s+(?:<[^>]*>\s+)?(?:[\w.]+\.)?(\w+)"), "fn"),
    ],
    "swift": [
        (
            re.compile(
                r"^(\s*)(?:(?:public|private|internal|fileprivate|open|final|indirect)\s+)*"
                r"(?P<kind>class|struct|enum|protocol|extension|actor)\s+(\w+)"
            ),
            "class",
        ),
        (
            re.compile(
                r"^(\s*)(?:(?:public|private|internal|fileprivate|open|static|class|override|mutating)\s+)*"
                r"func\s+(\w+)"
            ),
            "fn",
        ),
    ],
    "csharp": [
        (
            re.compile(
                r"^(\s*)(?:[\w@]+\s+)*(?P<kind>class|interface|struct|record|enum|namespace)\s+(\w+)"
            ),
            "class",
        ),
        (
            re.compile(
                r"^(\s*)(?:(?:public|private|protected|internal|static|virtual|override|abstract|async|sealed)\s+)+"
                r"[\w<>[\],.?]+\s+(\w+)\s*\([^;]*\)\s*\{"
            ),
            "method",
        ),
    ],
    "scala": [
        (
            re.compile(
                r"^(\s*)(?:(?:case|abstract|final|sealed|implicit)\s+)*"
                r"(?P<kind>class|object|trait|enum)\s+(\w+)"
            ),
            "class",
        ),
        (re.compile(r"^(\s*)(?:(?:override|private|protected|final)\s+)*def\s+(\w+)"), "def"),
    ],
    "zig": [
        (re.compile(r"^(\s*)(?:pub\s+)?fn\s+(\w+)"), "fn"),
        (
            re.compile(
                r"^(\s*)(?:pub\s+)?(?:const|var)\s+(\w+)\s*=\s*(?:packed\s+|extern\s+)?(?P<kind>struct|enum|union|opaque)\b"
            ),
            "struct",
        ),
        (re.compile(r"^(\s*)(?:pub\s+)?(?:const|var)\s+(\w+)\s*="), "const"),
    ],
    "php": [
        (
            re.compile(r"^(\s*)(?:[\w\\]+\s+)*(?P<kind>class|interface|trait|enum)\s+(\w+)"),
            "class",
        ),
        (re.compile(r"^(\s*)(?:[\w]+\s+)*function\s+&?(\w+)"), "function"),
    ],
    "ruby": [
        (re.compile(r"^(\s*)(?P<kind>class|module)\s+([\w:]+)"), "class"),
        (re.compile(r"^(\s*)def\s+(?:self\.)?(\w+[?!=]?)"), "def"),
    ],
    "elixir": [
        (re.compile(r"^(\s*)defmodule\s+([\w.]+)"), "mod"),
        (re.compile(r"^(\s*)(?:def|defp|defmacro|defmacrop)\s+(\w+[?!]?)"), "def"),
    ],
    "lua": [(re.compile(r"^(\s*)(?:local\s+)?function\s+([\w.:]+)"), "function")],
    "bash": [(re.compile(r"^(\s*)(?:function\s+)?(\w+)\s*(?:\(\))?\s*\{"), "function")],
    "sql": [
        (
            re.compile(
                r"^(\s*)create\s+(?:or\s+replace\s+)?(?:temp(?:orary)?\s+)?(?P<kind>table|view|function|procedure|index|trigger)\s+(?:if\s+not\s+exists\s+)?([\w.\"]+)",
                re.IGNORECASE,
            ),
            "type",
        )
    ],
    "markdown": [(re.compile(r"^(#+)\s+(.+)$"), "heading")],
    "toml": [(re.compile(r"^(\s*)\[+([^\]]+)\]+"), "mod")],
    "yaml": [(re.compile(r"^(\s*)([A-Za-z_][\w-]*):(?:\s*$|.*\|$)"), "type")],
    "css": [(re.compile(r"^(\s*)([.#@]?[\w-]+(?:\s+[^{]+)?)\s*\{"), "type")],
    "python": [(re.compile(r"^(\s*)(?P<kind>class|def)\s+(\w+)"), "def")],
}

_ALIASES: dict[str, str] = {
    "typescript": "javascript",
    "tsx": "javascript",
    "jsx": "javascript",
    "cpp": "c",
    "h": "c",
    "hpp": "c",
    "sh": "bash",
    "scss": "css",
    "less": "css",
    "yml": "yaml",
}

_BRACE_LANGS = frozenset(
    {
        "javascript",
        "typescript",
        "tsx",
        "jsx",
        "rust",
        "go",
        "c",
        "cpp",
        "java",
        "kotlin",
        "swift",
        "csharp",
        "scala",
        "zig",
        "php",
        "bash",
        "css",
        "scss",
        "less",
    }
)

_LINE_COMMENTS: dict[str, str] = {
    "python": "#",
    "ruby": "#",
    "elixir": "#",
    "bash": "#",
    "toml": "#",
    "yaml": "#",
    "lua": "--",
    "sql": "--",
}

_EXT_LANG: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "jsx",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".rs": "rust",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hpp": "cpp",
    ".hh": "cpp",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".cs": "csharp",
    ".scala": "scala",
    ".sc": "scala",
    ".zig": "zig",
    ".php": "php",
    ".rb": "ruby",
    ".ex": "elixir",
    ".exs": "elixir",
    ".lua": "lua",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".sql": "sql",
    ".md": "markdown",
    ".markdown": "markdown",
    ".toml": "toml",
    ".yml": "yaml",
    ".yaml": "yaml",
    ".css": "css",
    ".scss": "scss",
    ".less": "less",
}

_SHEBANG_LANG: tuple[tuple[str, str], ...] = (
    ("python", "python"),
    ("node", "javascript"),
    ("deno", "typescript"),
    ("bun", "typescript"),
    ("ruby", "ruby"),
    ("php", "php"),
    ("lua", "lua"),
    ("bash", "bash"),
    ("zsh", "bash"),
    ("sh", "bash"),
)

_MAX_SIG = 96


def detect_language(text: str, path: str = "") -> str:
    if path:
        dot = path.rfind(".")
        if dot != -1:
            lang = _EXT_LANG.get(path[dot:].lower())
            if lang:
                return lang
    first = text.splitlines()[0].strip() if text else ""
    if first.startswith("#!"):
        low = first.lower()
        for token, lang in _SHEBANG_LANG:
            if token in low:
                return lang
    sample = text[:2000]
    if re.search(r"^\s*(?:defmodule\s+[\w.]+|defp\s+\w+|def\s+\w+.*\bdo\s*$)", sample, re.M):
        return "elixir"
    if re.search(r"^\s*(?:pub\s+)?(?:fn|struct|enum|impl|trait)\s+\w+", sample, re.M):
        return "rust"
    if re.search(r"^\s*func\s+(?:\([^)]*\)\s*)?\w+", sample, re.M):
        return "go" if "package " in sample else "swift"
    if re.search(r"^\s*(?:import\s+\w+|from\s+\w+\s+import|def\s+\w+\s*\()", sample, re.M):
        return "python"
    if re.search(r"^\s*(?:export\s+)?(?:function|const|let|interface|type)\s+\w+", sample, re.M):
        return "typescript" if ": " in sample else "javascript"
    if re.search(
        r"^\s*create\s+(?:or\s+replace\s+)?(?:table|view|function|procedure)\b",
        sample,
        re.I | re.M,
    ):
        return "sql"
    if re.search(r"^#{1,6}\s+\S", sample, re.M):
        return "markdown"
    return "javascript"


def _brace_delta(line: str, in_block_comment: bool, line_comment: str) -> tuple[int, bool]:
    delta = 0
    i = 0
    n = len(line)
    in_str: str | None = None
    lc_len = len(line_comment)

    while i < n:
        ch = line[i]
        nxt = line[i + 1] if i + 1 < n else ""
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 2
                continue
            i += 1
            continue
        if in_str is not None:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if line_comment and line[i : i + lc_len] == line_comment:
            break
        if ch == "/" and nxt == "*":
            in_block_comment = True
            i += 2
            continue
        if ch in ('"', "'", "`"):
            in_str = ch
            i += 1
            continue
        if ch == "{":
            delta += 1
        elif ch == "}":
            delta -= 1
        i += 1
    return delta, in_block_comment


def _match_header(
    line: str, patterns: list[tuple[re.Pattern[str], str]]
) -> tuple[str, str, int] | None:
    for pattern, default_kind in patterns:
        match = pattern.match(line)
        if not match:
            continue
        kind = (match.groupdict().get("kind") or default_kind).split()[0].lower()
        if kind == "func":
            kind = "fn"
        name = match.group(match.lastindex or 1).strip()
        indent = len(match.group(1))
        return kind, name, indent
    return None


def parse_outline(text: str, language: str = "auto", path: str = "") -> list[Node]:
    if not language or language == "auto":
        language = detect_language(text, path)
    key = _ALIASES.get(language, language)
    patterns = _PATTERNS.get(key) or _PATTERNS["javascript"]
    lines = text.splitlines()
    if not lines:
        return []

    if language in _BRACE_LANGS or key in _BRACE_LANGS:
        line_comment = _LINE_COMMENTS.get(key, "//")
        return _parse_braces(lines, patterns, line_comment)
    return _parse_indent(lines, patterns)


def _parse_braces(
    lines: list[str], patterns: list[tuple[re.Pattern[str], str]], line_comment: str
) -> list[Node]:
    items: list[Node] = []
    stack: list[tuple[Node, int]] = []
    depth = 0
    in_block_comment = False

    for number, line in enumerate(lines, 1):
        delta, in_block_comment = _brace_delta(line, in_block_comment, line_comment)
        prev_depth = depth
        header = _match_header(line, patterns) if (not in_block_comment or "{" in line) else None

        if header is not None:
            kind, name, _ = header
            node = Node(
                kind=kind, name=name, start=number, end=number, signature=line.strip()[:_MAX_SIG]
            )
            (stack[-1][0].children if stack else items).append(node)
            if delta > 0 or ("{" in line and delta == 0):
                stack.append((node, prev_depth))
        depth = max(0, depth + delta)
        while stack and depth <= stack[-1][1]:
            node, _ = stack.pop()
            node.end = number

    while stack:
        node, _ = stack.pop()
        node.end = len(lines)
    return items


def _parse_indent(lines: list[str], patterns: list[tuple[re.Pattern[str], str]]) -> list[Node]:
    found: list[tuple[int, Node]] = []
    for number, line in enumerate(lines, 1):
        header = _match_header(line, patterns)
        if header is not None:
            kind, name, indent = header
            found.append(
                (
                    indent,
                    Node(
                        kind=kind,
                        name=name,
                        start=number,
                        end=number,
                        signature=line.strip()[:_MAX_SIG],
                    ),
                )
            )
    items: list[Node] = []
    stack: list[tuple[int, Node]] = []
    for indent, node in found:
        node.end = len(lines)
        while stack and stack[-1][0] >= indent:
            parent = stack.pop()[1]
            parent.end = max(parent.start, node.start - 1)
        (stack[-1][1].children if stack else items).append(node)
        stack.append((indent, node))
    return items


if __name__ == "__main__":
    import json
    import sys
    from pathlib import Path

    _SKIP_DIRS = {".git", ".venv", "__pycache__", "node_modules", ".pytest_cache", ".ruff_cache"}
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")

    if target.is_file():
        files = [target]
    else:
        files = [
            p
            for p in sorted(target.rglob("*"))
            if p.is_file()
            and p.suffix.lower() in _EXT_LANG
            and not any(part in _SKIP_DIRS for part in p.parts)
        ]

    results = []
    for p in files:
        text = p.read_text(encoding="utf-8", errors="replace")
        lang = detect_language(text, str(p))
        outline = parse_outline(text, lang, path=str(p))
        results.append({"path": str(p), "language": lang, "nodes": outline})

    print(json.dumps(results, default=lambda o: o.__dict__, indent=2))
