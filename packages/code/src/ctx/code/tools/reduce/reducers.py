"""Structured reducers for the commands that dominate an agent's context.

Each reducer turns one command's real output into the lines that carry its meaning:
failures with their assertion, the summary, the branch and the changed paths. These
work on already-captured output; command dispatch (which reducer to run) lives in
:mod:`ctx.code.tools.reduce.dispatch`, and no reducer rewrites the command it describes.
"""

from __future__ import annotations

import re

from .text import collapse_repeats, drop_noise, head_tail, squeeze, truncate

CAP_ERRORS = 20
CAP_WARNINGS = 10
CAP_LIST = 20
CAP_INVENTORY = 50

# -- pytest ---------------------------------------------------------------------------

PYTEST_SUMMARY = re.compile(
    r"^(?:=+\s*)?\d+ [A-Za-z][^=\n]*?(?:, \d+ [A-Za-z][^=\n]*?)*"
    r"(?: in \d+(?:\.\d+)?s(?: \([^)]*\))?)?(?:\s*=+)?$"
)
PYTEST_FAILURE_HEADER = re.compile(r"^_{3,} (.+?) _{3,}$")
PYTEST_FAILED_LINE = re.compile(r"^(FAILED|ERROR) (\S+)(?: - (.*))?$")


def reduce_pytest(raw: str) -> str:
    """Failures with a short traceback, then the summary line; passes collapse to a count."""
    lines = drop_noise(raw.splitlines())
    if not lines:
        return raw
    failures: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    summary: list[str] = []
    for line in lines:
        header = PYTEST_FAILURE_HEADER.match(line)
        if header:
            if current:
                failures.append(current)
            current = (header.group(1), [])
            continue
        failed = PYTEST_FAILED_LINE.match(line)
        if failed:
            if current:
                failures.append(current)
                current = None
            detail = f" — {truncate(failed.group(3), 100)}" if failed.group(3) else ""
            failures.append((f"{failed.group(2)}{detail}", []))
            continue
        if current is not None:
            if line.strip().startswith("=") and PYTEST_SUMMARY.match(line):
                failures.append(current)
                current = None
            elif line.strip().startswith(("E ", "E\t")) or (line.strip() and len(current[1]) < 6):
                current[1].append(line.strip())
            continue
        if PYTEST_SUMMARY.match(line.strip()) or re.search(
            r"\b(failed|passed|error|skipped|xfailed)\b", line
        ):
            summary.append(line.strip())
    if current:
        failures.append(current)

    seen: set[str] = set()
    unique: list[tuple[str, list[str]]] = []
    for item in failures:
        if item[0] in seen:
            continue
        seen.add(item[0])
        unique.append(item)
    out: list[str] = []
    for index, (title, body) in enumerate(unique[:CAP_WARNINGS], 1):
        out.append(f"{index}. {title}")
        for body_line in body[:4]:
            out.append(f"   {truncate(body_line, 160)}")
    if len(unique) > CAP_WARNINGS:
        out.append(f"… {len(unique) - CAP_WARNINGS} more failures")
    if summary:
        out.append("")
        out.extend(dict.fromkeys(summary[-3:]))
    if not failures and not summary:
        return "\n".join(head_tail(lines, 5, 5))
    if not failures:
        out.insert(0, "no failures")
    return "\n".join(out)


# -- cargo / npm / go test -------------------------------------------------------------

CARGO_FAILED = re.compile(r"^test (\S+) \.\.\. FAILED$")
CARGO_SUMMARY = re.compile(r"^test result: (.+)$")
CARGO_ERROR = re.compile(
    r"^(?:error(?:\[[^\]]+\])?: .+|warning: .+|thread '.*' panicked at .+|attempt to .+|"
    r"assertion .+|left: .+|right: .+|\s+--> .+)$"
)
NPM_FAIL = re.compile(r"^\s*(?:FAIL|×|✕|✗)\s+(.+)$")
NPM_SUMMARY = re.compile(r"^\s*(?:Tests?|Test Files|Snapshots|Time|Duration)\s*:?\s*(.+)$")


def reduce_cargo_test(raw: str) -> str:
    """Failed test names, the panic blocks that explain them, then the `test result` lines."""
    lines = drop_noise(raw.splitlines())
    failed = [CARGO_FAILED.match(line) for line in lines]
    names = [match.group(1) for match in failed if match]
    results = [line.strip() for line in lines if CARGO_SUMMARY.match(line)]
    errors = [line for line in lines if CARGO_ERROR.match(line)]
    out: list[str] = []
    for name in names[:CAP_ERRORS]:
        out.append(f"FAILED {name}")
    if len(names) > CAP_ERRORS:
        out.append(f"… {len(names) - CAP_ERRORS} more failures")
    for line in errors[:CAP_ERRORS]:
        out.append(truncate(line, 160))
    for line in results:
        out.append(line.strip())
    if not out:
        return "\n".join(head_tail(lines, 3, 8))
    return "\n".join(out)


def reduce_npm_test(raw: str) -> str:
    """Failing spec names plus the counts line; the per-test chatter goes away."""
    lines = drop_noise(raw.splitlines())
    out: list[str] = []
    for line in lines:
        if NPM_FAIL.match(line):
            out.append(truncate(line.strip(), 160))
        elif NPM_SUMMARY.match(line):
            out.append(line.strip())
    if not out:
        return "\n".join(head_tail(lines, 3, 8))
    return "\n".join(out[: CAP_ERRORS + CAP_LIST])


def reduce_go_test(raw: str) -> str:
    lines = drop_noise(raw.splitlines())
    keep = [
        line
        for line in lines
        if line.startswith(
            ("FAIL", "--- FAIL", "ok  ", "PASS", "panic:", "cannot find", "exit status")
        )
        or re.match(r"^\s+\S+\.go:\d+:", line)
    ]
    if not keep:
        return "\n".join(head_tail(lines, 3, 5))
    return "\n".join(keep[: CAP_ERRORS + CAP_LIST])


# -- git -------------------------------------------------------------------------------

STATUS_CODES = {
    "M ": "modified (staged)",
    " M": "modified",
    "??": "untracked",
    "A ": "added",
    " D": "deleted",
    "D ": "deleted (staged)",
    "R ": "renamed",
    "UU": "conflicted",
}


def reduce_git_status(porcelain: str) -> str:
    """One header line, one line per changed path, counts when the list is long."""
    lines = [line for line in porcelain.splitlines() if line.strip()]
    if not lines:
        return "clean — nothing to commit"
    branch = lines[0][3:] if lines[0].startswith("## ") else ""
    entries = [line for line in lines[1:] if len(line) > 3]
    out: list[str] = [f"* {branch}"] if branch else []
    staged = [line for line in entries if line[0] not in " ?"]
    unstaged = [line for line in entries if line[0] == " " and line[1] != " "]
    untracked = [line for line in entries if line.startswith("??")]

    def show(label: str, group: list[str]) -> None:
        for line in group[:CAP_LIST]:
            code = line[:2]
            kind = STATUS_CODES.get(code, "changed")
            out.append(f"  {kind}: {line[3:]}")
        if len(group) > CAP_LIST:
            out.append(f"  … {len(group) - CAP_LIST} more")

    show("staged", staged)
    show("unstaged", unstaged)
    show("untracked", untracked)
    if not entries:
        out.append("clean — nothing to commit")
    else:
        out.append(f"{len(staged)} staged, {len(unstaged)} unstaged, {len(untracked)} untracked")
    return "\n".join(out)


GIT_LOG_COMMIT = re.compile(r"^commit ([0-9a-f]{7,40})\b")
GIT_LOG_ONELINE = re.compile(r"^[0-9a-f]{7,40}\b")


def reduce_git_log(raw: str, limit: int = CAP_LIST) -> str:
    """One line per commit: hash and subject. Bodies are dropped.

    Handles both ``git log --oneline`` (bare hash) and the default ``commit <hash>``
    format, so the reducer works without force-rewriting the command's flags.
    """
    out: list[str] = []
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        commit = GIT_LOG_COMMIT.match(line)
        if commit:
            subject = ""
            follow = index + 1
            while follow < len(lines) and not GIT_LOG_COMMIT.match(lines[follow]):
                if lines[follow].startswith("    ") and lines[follow].strip():
                    subject = lines[follow].strip()
                    break
                follow += 1
            out.append(truncate(f"{commit.group(1)[:7]} {subject}".strip(), 140))
        elif GIT_LOG_ONELINE.match(line):
            out.append(truncate(line, 140))
    if not out:
        return "\n".join(head_tail(squeeze(lines), 5, 5))
    if len(out) > limit:
        out = [*out[:limit], f"… {len(out) - limit} more commits"]
    return "\n".join(out)


def reduce_git_diff(raw: str, max_lines: int = 200) -> str:
    """Per file: a `+n -m` count, then hunks with long unchanged runs dropped."""
    out: list[str] = []
    added = removed = 0
    file_header = ""
    shown = 0
    context_run = 0

    def flush() -> None:
        nonlocal added, removed, shown, context_run
        if file_header and (added or removed):
            out.append(f"  {file_header}: +{added} -{removed}")
        added = removed = 0
        context_run = 0
        shown = 0

    for line in raw.splitlines():
        if line.startswith(("--- ", "+++ ", "index ")):
            if not line.startswith("index "):
                out.append(line)
            continue
        if line.startswith("diff --git"):
            flush()
            parts = line.split(" b/", 1)
            file_header = parts[1] if len(parts) == 2 else line
            out.append(line)
            continue
        if line.startswith("@@"):
            out.append(line)
            context_run = 0
            continue
        if not file_header:
            out.append(line)
            continue
        if line.startswith("+"):
            added += 1
            out.append(line)
            shown += 1
            context_run = 0
        elif line.startswith("-"):
            removed += 1
            out.append(line)
            shown += 1
            context_run = 0
        else:
            context_run += 1
            if context_run <= 2:
                out.append(line)
            elif context_run == 3:
                out.append(" …")
        if shown >= max_lines:
            out.append(f"… diff truncated after {max_lines} changed lines")
            break
    flush()
    text = "\n".join(out)
    return text if len(text) < len(raw) else raw


def reduce_git_fetch(raw: str) -> str:
    lines = [line for line in raw.splitlines() if line.strip()]
    changed = [line for line in lines if re.search(r"->|\* \[new|\[deleted\]", line)]
    if not changed:
        return "up to date"
    return "\n".join(head_tail(changed, CAP_LIST, 5))


# -- file listing and search -----------------------------------------------------------


def reduce_ls_long(raw: str) -> str:
    """Names with a type mark and a size, one per line, without the permission noise."""
    out: list[str] = []
    for line in raw.splitlines():
        if not line.strip() or line.startswith("total "):
            continue
        parts = line.split(maxsplit=8)
        if len(parts) < 9:
            out.append(line.rstrip())
            continue
        permissions, size, name = parts[0], parts[4], parts[8]
        kind = (
            "d" if permissions.startswith("d") else ("l" if permissions.startswith("l") else "-")
        )
        out.append(
            f"{kind} {int(size):>9}  {name}" if size.isdigit() else f"{kind} {size:>9}  {name}"
        )
    if len(out) > CAP_INVENTORY:
        out = [*out[:CAP_INVENTORY], f"… {len(out) - CAP_INVENTORY} more entries"]
    return "\n".join(out)


def reduce_tree(raw: str) -> str:
    lines = [line.rstrip() for line in raw.splitlines() if line.strip()]
    if len(lines) <= CAP_LIST:
        return "\n".join(lines)
    summary = next((line for line in reversed(lines) if re.search(r"\d+ director", line)), "")
    head = lines[:CAP_LIST]
    return "\n".join(
        [*head, f"… {len(lines) - CAP_LIST - 1} more entries…", summary or ""]
    ).rstrip()


RG_MATCH = re.compile(r"^(?P<file>[^:\n]+?)(?::(?P<line>\d+))?[:-](?P<text>.*)$")


SEARCH_GROUP_THRESHOLD = 30


def reduce_search(raw: str) -> str:
    """Group matches by file with a count, so a wide grep costs one line per file."""
    if len(raw.splitlines()) < SEARCH_GROUP_THRESHOLD:
        return raw.rstrip()
    groups: dict[str, list[tuple[str, str]]] = {}
    other: list[str] = []
    for line in raw.splitlines():
        match = RG_MATCH.match(line)
        if match:
            groups.setdefault(match.group("file"), []).append(
                (match.group("line"), match.group("text"))
            )
        elif line.strip():
            other.append(line)
    if not groups:
        text = "\n".join(head_tail(other, CAP_LIST, 5))
        return text if len(text) < len(raw) else raw.rstrip()
    out: list[str] = []
    for path, matches in list(groups.items())[:CAP_LIST]:
        out.append(f"{path} ({len(matches)})")
        for number, text in matches[:3]:
            out.append(f"  {number}: {truncate(text.strip(), 120)}")
        if len(matches) > 3:
            out.append(f"  … {len(matches) - 3} more")
    if len(groups) > CAP_LIST:
        out.append(f"… {len(groups) - CAP_LIST} more files")
    text = "\n".join(out)
    return text if len(text) < len(raw) else raw.rstrip()


# -- linters ---------------------------------------------------------------------------

RUFF_LINE = re.compile(
    r"^(?P<file>[^:\n]+):(?P<line>\d+):(?P<col>\d+): (?P<code>[A-Z]+\d+) (?P<msg>.+)$"
)
MYPY_LINE = re.compile(
    r"^(?P<file>[^:\n]+):(?P<line>\d+): (?P<kind>error|note|warning): (?P<msg>.+)$"
)


def reduce_ruff(raw: str) -> str:
    """Group findings by rule: the rule name and count once, then the locations."""
    rules: dict[str, list[str]] = {}
    for line in raw.splitlines():
        match = RUFF_LINE.match(line.strip())
        if not match:
            continue
        rules.setdefault(match.group("code"), []).append(
            f"{match.group('file')}:{match.group('line')}"
        )
    if not rules:
        return raw.strip()
    total = sum(len(items) for items in rules.values())
    out = [f"{total} findings"]
    for code, locations in sorted(rules.items(), key=lambda item: -len(item[1])):
        out.append(f"  {code} ×{len(locations)}: {', '.join(locations[:5])}")
        if len(locations) > 5:
            out.append(f"    … {len(locations) - 5} more")
    return "\n".join(out)


def reduce_mypy(raw: str) -> str:
    errors = [line for line in raw.splitlines() if MYPY_LINE.match(line.strip())]
    summary = [
        line
        for line in raw.splitlines()
        if line.startswith("Found ") or line.startswith("Success")
    ]
    if not errors:
        return "\n".join(summary) if summary else raw.strip()
    return "\n".join([*errors[:CAP_ERRORS], *summary])


# -- installs and process tables -------------------------------------------------------

INSTALL_SUMMARY = re.compile(
    r"^(Successfully installed|Requirement already satisfied|added \d+ packages|up to date|"
    r"ERROR[: ]|error[: ]|npm ERR!|Installing|Resolved|Prepared|Removed \d+)"
)


def reduce_install(raw: str) -> str:
    lines = drop_noise(raw.splitlines())
    kept = [line for line in lines if INSTALL_SUMMARY.search(line)]
    if not kept:
        return "\n".join(head_tail(lines, 3, 8))
    if any(re.match(r"^(ERROR|error|npm ERR!)", line) for line in kept):
        return "\n".join(collapse_repeats(kept[:CAP_ERRORS]))
    return "\n".join(dict.fromkeys(truncate(line, 160) for line in kept[:CAP_LIST]))


def reduce_table(raw: str, columns: int = 8) -> str:
    """Keep the header row and the first cells of each row, drop the footer noise."""
    lines = [line for line in raw.splitlines() if line.strip()]
    if len(lines) <= CAP_LIST:
        return "\n".join(truncate(line, 160) for line in lines)
    header, rows = lines[0], lines[1:]
    out = [truncate(header, 160)]
    for row in rows[:CAP_LIST]:
        out.append(truncate(row, 160))
    if len(rows) > CAP_LIST:
        out.append(f"… {len(rows) - CAP_LIST} more rows")
    return "\n".join(out)


REDUCERS = {
    "pytest": reduce_pytest,
    "cargo_test": reduce_cargo_test,
    "npm_test": reduce_npm_test,
    "go_test": reduce_go_test,
    "git_status": reduce_git_status,
    "git_diff": reduce_git_diff,
    "git_log": reduce_git_log,
    "git_fetch": reduce_git_fetch,
    "ruff": reduce_ruff,
    "mypy": reduce_mypy,
    "install": reduce_install,
    "table": reduce_table,
    "tree": reduce_tree,
    "ls": reduce_ls_long,
    "search": reduce_search,
}
