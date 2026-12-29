"""Reactive properties for ctx.term widgets."""

from __future__ import annotations

import copy
import inspect
from collections.abc import Callable
from typing import Any

__all__ = ["Reactive", "reactive"]


class Reactive[T]:
    """Descriptor storing a value per-instance and firing watchers."""

    def __init__(
        self,
        default: T | None = None,
        *,
        default_factory: Callable[[], T] | None = None,
        init: bool = True,
        layout: bool = False,
        repaint: bool = True,
    ) -> None:
        self.default = default
        self.default_factory = default_factory
        self.init = init
        self.layout = layout
        self.repaint = repaint
        self.name = ""
        self.private = ""

    def __set_name__(self, owner: type[Any], name: str) -> None:
        self.name = name
        self.private = f"_reactive_{name}"

    def __get__(self, instance: Any, owner: type[Any] | None = None) -> Any:
        if instance is None:
            return self
        if self.private not in instance.__dict__:
            if self.default_factory is not None:
                value = self.default_factory()
            elif callable(self.default):
                value = self.default()
            else:
                value = copy.deepcopy(self.default)
            instance.__dict__[self.private] = value
        return instance.__dict__[self.private]

    def __set__(self, instance: Any, value: T) -> None:
        old = self.__get__(instance, type(instance))
        for prefix in ("_validate_", "validate_"):
            validator = getattr(instance, f"{prefix}{self.name}", None)
            if callable(validator):
                value = validator(value)
        if old == value:
            return
        instance.__dict__[self.private] = value
        watcher = getattr(instance, f"watch_{self.name}", None)
        if callable(watcher):
            params = [
                parameter
                for parameter in inspect.signature(watcher).parameters.values()
                if parameter.kind
                in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)
            ]
            if len(params) >= 2:
                watcher(old, value)
            elif len(params) == 1:
                watcher(value)
            else:
                watcher()
        refresh = getattr(instance, "refresh", None)
        if callable(refresh) and getattr(instance, "mounted", False):
            refresh(layout=self.layout)


def reactive[T](
    default: T | None = None,
    *,
    default_factory: Callable[[], T] | None = None,
    init: bool = True,
    layout: bool = False,
    repaint: bool = True,
) -> Any:
    return Reactive(
        default, default_factory=default_factory, init=init, layout=layout, repaint=repaint
    )
