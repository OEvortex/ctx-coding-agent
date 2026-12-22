"""The sandbox's importable surface, read from the port's own registry.

The point of checking against a *runtime* table rather than a hand-written stub set is the one
``docs/type-checking.md`` makes: code that reaches for something the sandbox does not implement
fails the check up front, instead of failing at run time. So a name is "supported" here exactly
when the module builder the import gate uses exports it.
"""

from __future__ import annotations

from typing import Any


class Surface:
    """What a checked snippet may import, and what each module exports."""

    def __init__(self, allow_host_modules: bool = False) -> None:
        from sandbox.rt.interpreter import Interpreter
        from sandbox.rt.modules import available
        from sandbox.rt.stdlib import BLOCKED, UNSAFE_HOST_MODULES, UNSUPPORTED

        self.modules: set[str] = set(available())
        if allow_host_modules:
            self.modules |= set(UNSAFE_HOST_MODULES)
        self.unavailable: dict[str, str] = dict(UNSUPPORTED)
        self.blocked: frozenset[str] = BLOCKED
        # A throwaway session builds the modules once, so their export lists are the real ones.
        self._interp: Any = Interpreter(None, None, {})
        self._interp.allow_host_modules = allow_host_modules
        self._exports: dict[str, dict[str, Any]] = {}
        self.builtins: dict[str, Any] = dict(self._interp.builtins)

    def exports(self, dotted: str) -> dict[str, Any] | None:
        """The attributes a module exports, or ``None`` when the sandbox cannot import it."""
        if dotted in self._exports:
            return self._exports[dotted]
        if dotted not in self.modules:
            return None
        from sandbox.rt.modules import import_module

        try:
            module = import_module(self._interp, dotted)
        except Exception:  # a builder that refuses is simply not a surface
            return None
        self._exports[dotted] = dict(module.attrs)
        return self._exports[dotted]

    def importable(self, dotted: str) -> bool:
        """Whether ``import dotted`` can succeed at run time."""
        if dotted in self.modules:
            return True
        top = dotted.split(".")[0]
        return top in self.modules and dotted in self.modules

    def reason(self, dotted: str) -> str:
        """Why a module cannot be imported, in the order the import gate would answer."""
        if dotted in self.blocked:
            return "the sandbox never reaches it"
        if dotted in self.unavailable:
            return f"sandbox leaves it out because it {self.unavailable[dotted]}"
        return "the sandbox does not provide it"
