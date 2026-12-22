"""``TypeAdapter.dump_python``/``dump_json``: the inference half of pydantic-core's serializers.

The reference writes a value by its validator's shape when the runtime type fits and falls back
to inference when it does not (``serialize.rs``). This slice covers the inference fallback — the
mode conversion, the recursion guard and the JSON document writer — which is what an
``Any``-shaped adapter and an untyped container need. Both walks are iterative, because the
guard's boundary is far deeper than Python's own recursion limit.
"""

from __future__ import annotations

import json as _json
from typing import Any

#: Nesting of inferred values the guard allows; the next level is refused.
RECURSION_LIMIT = 255

#: What the guard's refusal says.
DEPTH_EXCEEDED = "Maximum serialization depth exceeded"


class MontyValueError(ValueError):
    """The ``ValueError`` a refused dump raises; the sandbox maps it by type."""


def _frozen(value: Any) -> bool:
    return isinstance(value, bool)


def _is_untyped(hint: Any) -> bool:
    """Is the adapter's hint the ``Any`` that makes every level an inference step?

    The sandbox's typing objects answer attribute reads through their own protocol, which raises
    for a member they lack, so the hint is classified by its class name and repr instead.
    """
    kind = type(hint).__name__
    if kind == "_AnyMeta":
        return True
    try:
        return repr(hint) == "typing.Any"
    except Exception:
        return False


def dump_python(interp: Any, hint: Any, value: Any, *, mode: Any = "python", **_: Any) -> Any:
    """``dump_python``: the value rebuilt for ``mode``, with the guard only in JSON mode."""
    if mode == "json":
        return _walk(interp, value, json_mode=True)
    return _walk(
        interp, value, json_mode=False, boundary=None if not _is_untyped(hint) else RECURSION_LIMIT
    )


def dump_json(interp: Any, hint: Any, value: Any, *, indent: Any = None, **_: Any) -> bytes:
    """``dump_json``: the document as bytes, an inference failure wrapped in its own message."""
    del hint
    try:
        text = _write(interp, value, indent=indent)
    except MontyValueError as exc:
        raise MontyValueError(f"Error serializing to JSON: ValueError: {exc}") from None
    return text.encode()


def _containers(value: Any) -> tuple[str, Any] | None:
    if isinstance(value, list):
        return ("list", value)
    if isinstance(value, tuple):
        return ("tuple", value)
    if isinstance(value, dict):
        return ("dict", value)
    if isinstance(value, set | frozenset):
        return ("set", value)
    return None


def _walk(interp: Any, value: Any, *, json_mode: bool, boundary: int | None = None) -> Any:
    """A copy in Python mode, a JSON-compatible value in JSON mode, without host recursion."""
    shaped = _containers(value)
    if shaped is None:
        return _leaf(interp, value, json_mode)
    kind, source = shaped
    root: Any = _blank(kind)
    stack: list[tuple[str, Any, Any, int]] = [(kind, root, _iterator(kind, source), 1)]
    while stack:
        kind, out, items, depth = stack[-1]
        if json_mode and depth > RECURSION_LIMIT:
            raise MontyValueError(DEPTH_EXCEEDED)
        try:
            entry = next(items)
        except StopIteration:
            stack.pop()
            built = _finish(kind, out)
            if not stack:
                return built
            _append(stack[-1][0], stack[-1][1], built)
            continue
        if boundary is not None and depth >= boundary:
            _append(kind, out, source_value(source, entry, kind))
            continue
        child = _containers(source_value(source, entry, kind))
        if child is None:
            _append(kind, out, _leaf(interp, source_value(source, entry, kind), json_mode))
            continue
        child_kind, child_source = child
        child_out = _blank(child_kind)
        stack.append((child_kind, child_out, _iterator(child_kind, child_source), depth + 1))


def source_value(source: Any, entry: Any, kind: str) -> Any:
    return entry[1] if kind == "dict" else entry


def _iterator(kind: str, source: Any) -> Any:
    return iter(source.items()) if kind == "dict" else iter(source)


def _blank(kind: str) -> Any:
    return [] if kind in ("list", "tuple", "set", "dict") else None


def _append(kind: str, out: list[Any], item: Any) -> None:
    if kind == "dict":
        out.append(item)
    else:
        out.append(item)


def _finish(kind: str, out: list[Any]) -> Any:
    """The container an accumulated list of items stands for."""
    if kind == "dict":
        return dict(out)
    if kind == "tuple":
        return tuple(out)
    if kind == "set":
        return set(out)
    return out


def _leaf(interp: Any, value: Any, json_mode: bool) -> Any:
    """A value the walk does not descend into: JSON mode converts it, Python mode keeps it."""
    if not json_mode:
        return value
    if value is None or isinstance(value, bool | int | float | str):
        return value
    return _text(interp, value)


def _text(interp: Any, value: Any) -> str:
    from sandbox.rt.formatting import str_of

    return str_of(interp, value)


def _write(interp: Any, value: Any, *, indent: Any) -> str:
    """The document for one value, compact unless ``indent`` is given."""
    out: list[str] = []
    stack: list[tuple[str, Any, int]] = [("value", value, 1)]
    while stack:
        action, payload, depth = stack.pop()
        if action == "raw":
            out.append(payload)
            continue
        if depth > RECURSION_LIMIT:
            raise MontyValueError(DEPTH_EXCEEDED)
        shaped = _containers(payload)
        if shaped is None:
            out.append(_scalar(interp, payload))
            continue
        kind, source = shaped
        parts = list(source.items()) if kind == "dict" else list(source)
        open_, close = ("{", "}") if kind == "dict" else ("[", "]")
        if not parts:
            out.append(open_ + close)
            continue
        steps: list[tuple[str, Any, int]] = [("raw", close, depth)]
        for index, entry in enumerate(reversed(parts)):
            if kind == "dict":
                key, item = entry
                steps.append(("value", item, depth + 1))
                steps.append(("raw", f"{_key(interp, key)}:", depth))
            else:
                steps.append(("value", entry, depth + 1))
            if index != len(parts) - 1:
                steps.append(("raw", ",", depth))
        steps.append(("raw", open_, depth))
        stack.extend(steps)
    return "".join(out)


def _scalar(interp: Any, value: Any) -> str:
    if isinstance(value, str | bool | int | float) or value is None:
        return _json.dumps(value)
    return _json.dumps(_text(interp, value))


def _key(interp: Any, key: Any) -> str:
    """A dict key as JSON spells it: text keys quoted, other scalars written through."""
    if isinstance(key, str | bool | int | float) or key is None:
        return _json.dumps(key)
    return _json.dumps(_text(interp, key))
