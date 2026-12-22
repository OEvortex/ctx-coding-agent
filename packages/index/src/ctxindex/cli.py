"""Command line: skeletons, retrieval views, JSON, or token metrics for source files."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

from . import retrieve
from .skeleton import Skeleton, estimate_tokens, index_source, spec_for

SKIP_DIRS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
}

# A parse holds the GIL, so a directory of files only gets faster with processes. Below
# this many files the fork costs more than it saves.
PARALLEL_MIN_FILES = 24
PARALLEL_MAX_WORKERS = 6


def iter_files(targets: list[str], max_files: int | None = None) -> list[Path]:
    found: list[Path] = []
    for target in targets:
        path = Path(target)
        if path.is_dir():
            if any(part in SKIP_DIRS for part in path.parts):
                continue
            batch: list[Path] = []
            _scan(str(path), batch, max_files)
            found.extend(sorted(batch))
        elif spec_for(str(path)):
            found.append(path)
        if max_files and len(found) >= max_files:
            return found[:max_files]
    return found


def _scan(directory: str, found: list[Path], max_files: int | None) -> None:
    with os.scandir(directory) as entries:
        listed = sorted(entries, key=lambda entry: entry.name)
    for entry in listed:
        if max_files and len(found) >= max_files:
            return
        if entry.name in SKIP_DIRS:
            continue
        if entry.is_dir(follow_symlinks=False):
            _scan(entry.path, found, max_files)
        elif spec_for(entry.name) and entry.is_file():
            found.append(Path(entry.path))


def skeleton_for(path: Path, engine: str = "auto") -> Skeleton:
    text = path.read_text(encoding="utf-8", errors="replace")
    return index_source(text, str(path), engine=engine)


def relative(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        pass
    try:
        return str(path.resolve().relative_to(root.resolve()))
    except ValueError:
        return str(path)


def _row(job: tuple[str, str, int | None, int, str, str]) -> dict | None:
    """One file's metrics row, or None when `--max-lines` drops it."""
    path_arg, engine, max_lines, depth, root, format = job
    path = Path(path_arg)
    text = path.read_text(encoding="utf-8", errors="replace")
    skeleton = index_source(text, path_arg, engine=engine)
    if max_lines and skeleton.total_lines > max_lines:
        return None
    skeleton_text = skeleton.render(max_depth=depth, format=format)
    full_tokens = skeleton.full_tokens or estimate_tokens(text)
    skeleton_tokens = estimate_tokens(skeleton_text)
    return {
        "path": relative(path, Path(root)),
        "language": skeleton.language,
        "engine": skeleton.engine,
        "lines": skeleton.total_lines,
        "items": skeleton.count(),
        "full_tokens": full_tokens,
        "skeleton_tokens": skeleton_tokens,
        "ratio": round(full_tokens / skeleton_tokens, 2) if skeleton_tokens else None,
        "skeleton": skeleton_text,
    }


def _worker_count(count: int) -> int:
    if count < PARALLEL_MIN_FILES:
        return 1
    wanted = os.environ.get("CTXINDEX_JOBS")
    if wanted:
        try:
            return max(1, min(count, int(wanted)))
        except ValueError:
            pass
    return max(1, min(count // 8, os.cpu_count() or 1, PARALLEL_MAX_WORKERS))


def _rows_parallel(jobs: list[tuple], workers: int):
    """Rows in file order, parsed by a pool of processes."""
    from concurrent.futures import ProcessPoolExecutor
    from concurrent.futures.process import BrokenProcessPool

    sys.stdout.flush()
    sys.stderr.flush()
    chunk = max(1, len(jobs) // (workers * 8))
    done = 0
    while done < len(jobs):
        try:
            with ProcessPoolExecutor(max_workers=workers) as executor:
                for row in executor.map(_row, jobs[done:], chunksize=chunk):
                    done += 1
                    yield row
        except BrokenProcessPool:
            print("ctxindex: worker pool failed, finishing in one process", file=sys.stderr)
            for job in jobs[done:]:
                yield _row(job)
            return


def _rows(jobs: list[tuple]):
    workers = _worker_count(len(jobs))
    source = _rows_parallel(jobs, workers) if workers > 1 else (_row(job) for job in jobs)
    for row in source:
        if row is not None:
            yield row


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="ctxindex", description="Skeletons of source files.")
    parser.add_argument("targets", nargs="+", help="files or directories")
    parser.add_argument("--json", action="store_true", help="structured output")
    parser.add_argument(
        "--metrics", action="store_true", help="token and line metrics, no skeleton"
    )
    parser.add_argument("--max-lines", type=int, default=None, help="skip files longer than this")
    parser.add_argument("--depth", type=int, default=99, help="nesting depth to print")
    parser.add_argument("--max-files", type=int, default=None, help="stop after this many files")
    parser.add_argument(
        "--engine", choices=("auto", "ast", "tree-sitter"), default="auto", help="parser to use"
    )
    parser.add_argument(
        "--format",
        choices=("terse", "lean", "verbose"),
        default="terse",
        help="terse drops decoration and repeated names, lean also drops parameter types, "
        "verbose is the original `kind name @ Lx-y  signature`",
    )
    parser.add_argument(
        "--budget",
        type=int,
        default=None,
        metavar="N",
        help="print items in value order until N tokens, end with what was left out (per file)",
    )
    parser.add_argument(
        "--focus",
        default=None,
        metavar="PATTERN",
        help="only items whose name or signature contains PATTERN (regex, case-insensitive), "
        "with their ancestors",
    )
    parser.add_argument(
        "--window", default=None, metavar="START-END", help="print source lines with numbers"
    )
    parser.add_argument(
        "--at",
        type=int,
        default=None,
        metavar="LINE",
        help="print the body of the item containing LINE",
    )
    args = parser.parse_args(argv)

    view_flags = args.window is not None or args.at is not None or args.budget or args.focus
    if args.window is not None and args.at is not None:
        print("ctxindex: --window and --at are exclusive", file=sys.stderr)
        return 2
    if args.window is not None and _parse_window(args.window) is None:
        print(
            f"ctxindex: --window wants START-END (e.g. 120-144), got {args.window!r}",
            file=sys.stderr,
        )
        return 2
    if args.budget is not None and args.budget < 1:
        print("ctxindex: --budget wants a positive token count", file=sys.stderr)
        return 2

    root = Path.cwd().resolve()
    files = iter_files(args.targets, args.max_files)
    if not files:
        print("ctxindex: nothing to index", file=sys.stderr)
        return 1
    if (args.window is not None or args.at is not None) and len(files) > 1:
        print("ctxindex: --window and --at take a single file", file=sys.stderr)
        return 2

    rows: list[dict] = []
    if view_flags:
        for path in files:
            row, code = _view_row(path, args, root)
            if code:
                return code
            rows.append(row)
            if not args.metrics and not args.json:
                print(row["skeleton"] if args.at or args.window else row["skeleton"] + "\n")
    else:
        jobs = [
            (str(path), args.engine, args.max_lines, args.depth, str(root), args.format)
            for path in files
        ]
        for row in _rows(jobs):
            rows.append(row)
            if not args.metrics and not args.json:
                print(row["skeleton"])
                print()

    if args.json:
        print(json.dumps(rows, indent=2))
        return 0

    if args.metrics:
        _print_metrics(rows)

    return 0


def _parse_window(spec: str) -> tuple[int, int] | None:
    match = re.fullmatch(r"\s*(\d+)\s*(?:[-:]\s*(\d+)\s*)?", spec)
    if match is None:
        return None
    start = int(match.group(1))
    end = int(match.group(2)) if match.group(2) else start
    if start < 1 or end < start:
        return None
    return start, end


def _view_row(path: Path, args, root: Path) -> tuple[dict, int]:
    """One file's retrieval view plus its metrics row, or an empty row and an exit code."""
    text = path.read_text(encoding="utf-8", errors="replace")
    skeleton = index_source(text, str(path), engine=args.engine)
    if args.max_lines and skeleton.total_lines > args.max_lines:
        return {}, 0
    view, code = _view(text, skeleton, args)
    if code:
        return {}, code
    skeleton_tokens = estimate_tokens(view)
    full_tokens = skeleton.full_tokens or estimate_tokens(text)
    return {
        "path": relative(path, root),
        "language": skeleton.language,
        "engine": skeleton.engine,
        "lines": skeleton.total_lines,
        "items": skeleton.count(),
        "full_tokens": full_tokens,
        "skeleton_tokens": skeleton_tokens,
        "ratio": round(full_tokens / skeleton_tokens, 2) if skeleton_tokens else None,
        "skeleton": view,
    }, 0


def _view(text: str, skeleton: Skeleton, args) -> tuple[str, int]:
    """The skeleton, or the retrieval view the flags ask for, plus an exit code."""
    if args.at is not None:
        view = retrieve.at_view(text, skeleton, args.at, pattern=args.focus)
        if view is None:
            if args.at > skeleton.total_lines:
                print(
                    f"ctxindex: line {args.at} is past the end of {skeleton.path} "
                    f"({skeleton.total_lines} lines)",
                    file=sys.stderr,
                )
                return "", 1
            print(
                f"ctxindex: no item contains line {args.at} in {skeleton.path}; try --window",
                file=sys.stderr,
            )
            return "", 1
        return view, 0
    if args.budget is not None:
        return retrieve.budget_view(skeleton, args.budget, args.depth, args.focus), 0
    if args.window is not None:
        start, end = _parse_window(args.window) or (1, skeleton.total_lines)
        if start > skeleton.total_lines:
            print(
                f"ctxindex: line {start} is past the end of {skeleton.path} "
                f"({skeleton.total_lines} lines)",
                file=sys.stderr,
            )
            return "", 1
        window = retrieve.window_view(text, skeleton, start, end)
        if args.focus is not None:
            return f"{retrieve.focus_view(skeleton, args.focus, args.depth)}\n\n{window}", 0
        return window, 0
    if args.focus is not None:
        return retrieve.focus_view(skeleton, args.focus, args.depth), 0
    return skeleton.render(max_depth=args.depth, format=args.format), 0


def _print_metrics(rows: list[dict]) -> None:
    full = sum(row["full_tokens"] for row in rows)
    skel = sum(row["skeleton_tokens"] for row in rows)
    lines = sum(row["lines"] for row in rows)
    items = sum(row["items"] for row in rows)
    print(f"{'file':<52} {'lines':>6} {'items':>6} {'full':>8} {'skel':>7} {'x':>5}")
    for row in sorted(rows, key=lambda r: r["full_tokens"], reverse=True)[:40]:
        ratio = row["ratio"] or 0
        path = row["path"] if len(row["path"]) <= 52 else "…" + row["path"][-51:]
        print(
            f"{path:<52} {row['lines']:>6} {row['items']:>6} "
            f"{row['full_tokens']:>8} {row['skeleton_tokens']:>7} {ratio:>5.1f}"
        )
    saved = 100 * (1 - skel / full) if full else 0
    print()
    print(f"files {len(rows)} · lines {lines} · items {items}")
    print(f"tokens {full} full → {skel} skeleton ({saved:.1f}% saved, {full / max(skel, 1):.1f}x)")


if __name__ == "__main__":
    raise SystemExit(main())
