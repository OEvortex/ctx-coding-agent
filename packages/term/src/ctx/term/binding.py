"""Key bindings for the ctx.term application runtime."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Binding", "BindingSpec", "as_binding"]


@dataclass(frozen=True)
class Binding:
    key: str
    action: str
    description: str = ""
    show: bool = True
    priority: bool = False


type BindingSpec = Binding | tuple[str, str] | tuple[str, str, str]


def as_binding(spec: BindingSpec) -> Binding:
    if isinstance(spec, Binding):
        return spec
    key, action, *rest = spec
    return Binding(key, action, rest[0] if rest else "")
