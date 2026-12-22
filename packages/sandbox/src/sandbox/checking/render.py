"""ty's diagnostic renderings, reproduced for the diagnostics the checker emits.

``full`` is ty's default: a header, a ``-->`` location, the source lines involved with their
underlines, and the labels beneath them. The layout rules below are pinned by the reference's
own test snapshots (``crates/monty-python/tests/test_type_check.py``).
"""

from __future__ import annotations

import json

from sandbox.checking.diagnostics import Diagnostic, Label, Span

#: The formats ``checkout(type_check_format=...)`` accepts, in the order the error names them.
FORMATS = ("full", "concise", "azure", "json", "jsonlines", "rdjson", "pylint", "gitlab", "github")


def render(diagnostics: list[Diagnostic], source: str, filename: str, format: str) -> str:
    """Render ``diagnostics`` in ``format``, the way ty would."""
    if format == "full":
        return "".join(_full(item, source, filename) for item in diagnostics)
    if format == "concise":
        return "".join(_concise(item, filename) for item in diagnostics)
    if format == "pylint":
        return "".join(_pylint(item, filename) for item in diagnostics)
    if format == "azure":
        return "".join(_azure(item, filename) for item in diagnostics)
    if format == "github":
        return "".join(_github(item, filename) for item in diagnostics)
    if format == "gitlab":
        return "".join(_gitlab(item, filename) for item in diagnostics)
    if format == "json":
        return json.dumps([_json(item, filename) for item in diagnostics], indent=2)
    if format == "jsonlines":
        return "".join(json.dumps(_json(item, filename)) + "\n" for item in diagnostics)
    return "".join(_rdjson(item, filename) for item in diagnostics)


def _concise_message(item: Diagnostic) -> str:
    return item.concise or item.message


def _concise(item: Diagnostic, filename: str) -> str:
    return (
        f"{filename}:{item.span.row}:{item.span.column + 1}: "
        f"error[{item.name}] {_concise_message(item)}\n"
    )


def _pylint(item: Diagnostic, filename: str) -> str:
    return f"{filename}:{item.span.row}: [{item.name}] {_concise_message(item)}\n"


def _azure(item: Diagnostic, filename: str) -> str:
    return (
        f"##vso[task.logissue type=error;sourcepath={filename};"
        f"linenumber={item.span.row};columnnumber={item.span.column + 1};]"
        f"error[{item.name}] {_concise_message(item)}\n"
    )


def _github(item: Diagnostic, filename: str) -> str:
    end = item.span.end_column + 1
    return (
        f"::error title={item.name},file={filename},line={item.span.row},"
        f"col={item.span.column + 1},endLine={item.span.end_row},endColumn={end}"
        f"::{_concise_message(item)}\n"
    )


def _gitlab(item: Diagnostic, filename: str) -> str:
    payload = {
        "description": f"error[{item.name}] {_concise_message(item)}",
        "check_name": item.name,
        "fingerprint": f"{item.name}:{item.span.row}:{item.span.column}",
        "severity": "major",
        "location": {
            "path": filename,
            "lines": {"begin": item.span.row, "end": item.span.end_row},
        },
    }
    return json.dumps(payload) + "\n"


def _json(item: Diagnostic, filename: str) -> dict[str, object]:
    return {
        "message": item.message,
        "name": item.name,
        "location": {"column": item.span.column + 1, "row": item.span.row},
        "end_location": {"column": item.span.end_column + 1, "row": item.span.end_row},
        "filename": filename,
        "severity": item.severity,
    }


def _rdjson(item: Diagnostic, filename: str) -> str:
    payload = {
        "message": item.message,
        "location": {
            "path": filename,
            "range": {
                "start": {"line": item.span.row, "column": item.span.column + 1},
                "end": {"line": item.span.end_row, "column": item.span.end_column + 1},
            },
        },
        "code": {"value": item.name},
        "severity": "ERROR",
    }
    return json.dumps(payload) + "\n"


# -- the ``full`` rendering -------------------------------------------------


def _full(item: Diagnostic, source: str, filename: str) -> str:
    lines = source.splitlines()
    width = len(str(max(item.span.end_row, item.span.row)))
    out = [f"{item.severity}[{item.name}]: {item.message}\n"]
    out.append(f" {'-->'} {filename}:{item.span.row}:{item.span.column + 1}\n")
    out.append(f"{' ' * width} |\n")
    labels = item.labels or [Label(item.span, None, True)]
    rows = sorted({label.span.row for label in labels} | {item.span.row})
    for row in rows:
        text = lines[row - 1] if 1 <= row <= len(lines) else ""
        on_row = [label for label in labels if label.span.row == row]
        out.append(f"{row:>{width}} | {text}\n")
        out.extend(_markers(text, on_row, width))
    out.append("\n")
    return "".join(out)


def _markers(text: str, labels: list[Label], width: int) -> list[str]:
    """The underline row for one source line, then its labels beneath it."""
    if not labels:
        return []
    cells = [" "] * max(len(text), 1)
    for label in labels:
        start, end = _columns(label.span, len(text))
        for index in range(start, end):
            cells[index] = "^" if label.primary else "-"
    markers = "".join(cells).rstrip()
    gutter = " " * width
    spoken = [label for label in labels if label.message]
    if not spoken:
        return [f"{gutter} | {markers}\n"]
    if len(spoken) == 1:
        return [f"{gutter} | {markers} {spoken[0].message}\n"]
    primary = next((label for label in spoken if label.primary), None)
    out: list[str] = []
    if primary is not None:
        # The primary label rides on the marker row; the rest stack beneath it.
        out.append(f"{gutter} | {markers} {primary.message}\n")
        spoken = [label for label in spoken if label is not primary]
    ordered = sorted(spoken, key=lambda label: _columns(label.span, len(text))[0], reverse=True)
    bars = [" "] * max(len(text), 1)
    for label in spoken:
        bars[_columns(label.span, len(text))[0]] = "|"
    out.append(
        f"{gutter} | {markers}\n" if primary is None else f"{gutter} | {''.join(bars).rstrip()}\n"
    )
    if primary is None:
        out.append(f"{gutter} | {''.join(bars).rstrip()}\n")
    for index, label in enumerate(ordered):
        anchor = _columns(label.span, len(text))[0]
        pending = [" "] * max(len(text), 1)
        for other in ordered[index + 1 :]:
            pending[_columns(other.span, len(text))[0]] = "|"
        prefix = "".join(pending)[:anchor]
        out.append(f"{gutter} | {prefix}{label.message}\n")
    return out


def _columns(span: Span, length: int) -> tuple[int, int]:
    """The 0-based column range a label covers on one line, clamped to the text."""
    start = max(0, min(span.column, max(length, 1)))
    end = span.end_column if span.end_row == span.row else length
    return start, max(start + 1, min(end, max(length, 1)))
