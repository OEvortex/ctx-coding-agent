"""Preview or validate a genui-lang program from the command line.

python -m ctx.term.genui program.genui --cols 80
python -m ctx.term.genui program.genui --check
cat program.genui | python -m ctx.term.genui
"""

from __future__ import annotations

import argparse
import sys

from .runtime import render
from .validate import validate


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ctx.term.genui", description="Render or validate a genui-lang program."
    )
    parser.add_argument("path", nargs="?", help="program file (default: read stdin)")
    parser.add_argument("--cols", type=int, default=80, help="terminal width (default 80)")
    parser.add_argument(
        "--check",
        action="store_true",
        help="print validation problems to stderr; exit 1 when any are found",
    )
    args = parser.parse_args(argv)
    if args.path:
        try:
            with open(args.path, encoding="utf-8") as handle:
                source = handle.read()
        except OSError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    else:
        source = sys.stdin.read()
    if args.check:
        problems = validate(source)
        for problem in problems:
            location = f"line {problem['line']}: " if problem.get("line") else ""
            hint = f"  hint: {problem['hint']}" if problem.get("hint") else ""
            print(f"{location}{problem['message']}{hint}", file=sys.stderr)
        if problems:
            return 1
        print("ok")
        return 0
    rows = render(source, max(1, args.cols))
    if rows:
        print("\n".join(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
