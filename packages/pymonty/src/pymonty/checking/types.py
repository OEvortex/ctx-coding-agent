"""The small type lattice the checker reasons with.

It is deliberately thin: enough to name what an expression produces the way ty names it
(``Literal[1]``, ``list[int]``, ``int | None``) so a diagnostic reads like the reference's, and
``Unknown`` wherever this port cannot know — which keeps the checker from inventing errors.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

#: Kinds this port reasons about; everything else is ``unknown``.
BUILTIN_KINDS = frozenset({"int", "float", "str", "bool", "bytes", "complex", "none"})


@dataclass(frozen=True)
class Ty:
    """One inferred type."""

    kind: str
    args: tuple[Ty, ...] = ()
    name: str = ""
    value: Any = None

    def display(self) -> str:
        if self.kind == "literal":
            return f"Literal[{_literal_text(self.value)}]"
        if self.kind == "none":
            return "None"
        if self.kind == "unknown":
            return "Unknown"
        if self.kind == "class":
            return f"type[{self.name}]"
        if self.kind == "instance":
            return self.name
        if self.kind == "union":
            return " | ".join(member.display() for member in self.args)
        if self.kind == "callable":
            return "Callable[..., Unknown]"
        if self.kind in ("list", "set", "frozenset", "tuple"):
            return f"{self.kind}[{', '.join(arg.display() for arg in self.args)}]"
        if self.kind == "dict":
            return f"dict[{', '.join(arg.display() for arg in self.args)}]"
        if self.kind == "module":
            return f"<module {self.name!r}>"
        return self.kind

    @property
    def known(self) -> bool:
        return self.kind != "unknown"

    @property
    def literal_value(self) -> Any:
        return self.value

    def members(self) -> tuple[Ty, ...]:
        return self.args if self.kind == "union" else (self,)


UNKNOWN = Ty("unknown")
NONE = Ty("none")
INT = Ty("int")
FLOAT = Ty("float")
STR = Ty("str")
BOOL = Ty("bool")
BYTES = Ty("bytes")
COMPLEX = Ty("complex")

_BUILTINS: dict[str, Ty] = {
    "int": INT,
    "float": FLOAT,
    "str": STR,
    "bool": BOOL,
    "bytes": BYTES,
    "complex": COMPLEX,
}


def _literal_text(value: Any) -> str:
    """How ty prints a literal: strings in double quotes, everything else by its repr."""
    if isinstance(value, str):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return repr(value)


def builtin(name: str) -> Ty | None:
    return _BUILTINS.get(name)


def union(members: list[Ty]) -> Ty:
    flat: list[Ty] = []
    for member in members:
        for item in member.members():
            if item not in flat:
                flat.append(item)
    if len(flat) == 1:
        return flat[0]
    return Ty("union", tuple(flat))


def container(kind: str, args: list[Ty] | None = None) -> Ty:
    return Ty(kind, tuple(args or ()))


def literal(value: Any) -> Ty:
    if value is None:
        return NONE
    if isinstance(value, bool):
        return BOOL
    if isinstance(value, (int, float, str, bytes, complex)):
        return Ty("literal", value=value)
    return UNKNOWN


def of_python_value(value: Any) -> Ty:
    """The type of a native value a module exports (``math.pi``, ``math.sqrt``)."""
    if value is None:
        return NONE
    if isinstance(value, bool):
        return BOOL
    if isinstance(value, (int, float, str, bytes, complex)):
        return Ty(type(value).__name__)
    if getattr(value, "cls", None) is not None:
        return Ty("class", name=getattr(value, "name", ""))
    if callable(value):
        return Ty("callable")
    name = type(value).__name__
    builtin_ty = builtin(name)
    return builtin_ty if builtin_ty is not None else UNKNOWN


def assignable(value: Ty, declared: Ty) -> bool:
    """Whether a value of type ``value`` may go where ``declared`` is required.

    Unknown on either side is accepted: the checker reports only what it can prove.
    """
    if not declared.known or not value.known:
        return True
    if declared.kind == "union":
        return any(assignable(value, member) for member in declared.args)
    if value.kind == "union":
        return all(assignable(member, declared) for member in value.args)
    if declared.kind == "object":
        return True
    if declared.kind in ("list", "set", "frozenset", "tuple", "dict"):
        if value.kind != declared.kind:
            return False
        if not declared.args:
            return True
        return all(
            assignable(item, target)
            for item, target in zip(value.args, declared.args, strict=False)
        )
    if value.kind == "literal":
        return _literal_fits(value.value, declared)
    if declared.kind == "instance":
        return value.kind == "instance" and value.name == declared.name
    if declared.kind == "class":
        return value.kind == "class" and value.name == declared.name
    if declared.kind == "callable":
        return value.kind in ("callable", "class", "instance")
    return value.kind == declared.kind


def _literal_fits(value: Any, declared: Ty) -> bool:
    if declared.kind == "literal":
        return type(value) is type(declared.value) and value == declared.value
    if declared.kind == "none":
        return value is None
    if declared.kind == "bool":
        return isinstance(value, bool)
    if declared.kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    return type(value).__name__ == declared.kind
