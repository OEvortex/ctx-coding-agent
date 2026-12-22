"""Role-aware hashing, as the reference's ``types/key_hash.rs`` does it.

A value about to be stored in or looked up from a dict or set is hashed *through a role*, and a
refusal names both the value being placed and the innermost reason:

    cannot use 'tuple' as a dict key (unhashable type: 'list')
    cannot use 'Eq' as a set element (unhashable type: 'Eq')

``hash()`` itself stays bare (``unhashable type: 'list'``), so only the role-aware callers use
this module.
"""

from __future__ import annotations

from typing import Any

from pymonty.rt.classes import SandboxInstance
from pymonty.rt.exceptions import EXCEPTION_CLASSES, MontyExit


def unhashable_reason(interp: Any, value: Any, exc: BaseException | None = None) -> str:
    """The innermost reason a value cannot be hashed, spelled as CPython spells it."""
    if exc is not None:
        text = str(exc)
        marker = "unhashable type: "
        if marker in text:
            inner = text.split(marker, 1)[1].strip("'\"")
            return f"unhashable type: '{inner}'"
        if text:
            # An exact ``TypeError`` from ``__hash__`` names its own reason.
            return text
    if isinstance(value, tuple):
        for item in value:
            culprit = unhashable_reason(interp, item)
            if culprit:
                return f"unhashable type: '{culprit}'"
    return f"unhashable type: '{interp.type_name(value)}'"


def hashed(interp: Any, value: Any, role: str) -> Any:
    """``value``, hashed through ``role``; a refusal carries CPython's ``cannot use`` wording."""
    try:
        if isinstance(value, SandboxInstance):
            if not value.cls.lookup("__hash__")[0]:
                raise TypeError(f"unhashable type: '{interp.type_name(value)}'")
            interp.call_dunder(value, "__hash__", ())
        else:
            hash(value)
    except MontyExit as exc:
        if not isinstance(exc.value, TypeError):
            raise
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"cannot use '{interp.type_name(value)}' as a {role} "
                f"({unhashable_reason(interp, value, exc.value)})"
            ),
            exc.entries,
        ) from None
    except TypeError as exc:
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"cannot use '{interp.type_name(value)}' as a {role} "
                f"({unhashable_reason(interp, value, exc)})"
            )
        ) from None
    return value
