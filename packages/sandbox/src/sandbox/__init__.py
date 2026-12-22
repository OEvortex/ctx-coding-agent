"""``sandbox`` — a pure-Python, dependency-free reimplementation of the Monty sandbox.

The public surface mirrors ``pydantic_monty`` name for name, so ``import sandbox as
pydantic_monty`` runs Monty's own suite. Nothing outside the standard library is imported: the
evaluator is a tree-walking interpreter over our own IR (:mod:`sandbox.parser.ir`) and never calls
``exec``, ``eval`` or ``compile`` on sandboxed code.
"""

from __future__ import annotations

from typing import Literal

from sandbox.api import Monty, MontySession
from sandbox.errors import (
    Frame,
    MontyConfigurationError,
    MontyConnectError,
    MontyConversionError,
    MontyCrashedError,
    MontyDisconnectError,
    MontyError,
    MontyRefusedError,
    MontyRuntimeError,
    MontyShutdown,
    MontySyntaxError,
    MontyTypingError,
    SourceRange,
)
from sandbox.limits import ResourceLimits
from sandbox.rt.hostobjects import ClassInstance, ClassType
from sandbox.snapshots import (
    AsyncFunctionSnapshot,
    AsyncFutureSnapshot,
    AsyncNameLookupSnapshot,
    FunctionSnapshot,
    FutureSnapshot,
    MontyComplete,
    NameLookupSnapshot,
)
from sandbox.streams import CollectStreams, CollectString

__version__ = "0.1.0"

ExcType = Literal[
    "BaseException",
    "Exception",
    "SystemExit",
    "KeyboardInterrupt",
    "GeneratorExit",
    "ArithmeticError",
    "FloatingPointError",
    "OverflowError",
    "ZeroDivisionError",
    "AssertionError",
    "AttributeError",
    "BufferError",
    "EOFError",
    "ImportError",
    "ModuleNotFoundError",
    "LookupError",
    "IndexError",
    "KeyError",
    "MemoryError",
    "NameError",
    "UnboundLocalError",
    "NotImplementedError",
    "OSError",
    "RuntimeError",
    "RecursionError",
    "StopIteration",
    "SyntaxError",
    "TypeError",
    "ValueError",
    "FrozenInstanceError",
]


class _NotHandledSentinel:
    """The ``NOT_HANDLED`` singleton an OS callback returns to accept the default behaviour."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "NOT_HANDLED"


NOT_HANDLED = _NotHandledSentinel()


class MountDir:
    """A host directory offered to the sandbox (phase P2/P3)."""

    __slots__ = ("host_path", "mode", "mount_point")

    def __init__(self, host_path: str, mount_point: str = "/", mode: str = "ro") -> None:
        self.host_path = host_path
        self.mount_point = mount_point
        self.mode = mode

    def __repr__(self) -> str:
        return (
            f"MountDir(host_path={self.host_path!r}, "
            f"mount_point={self.mount_point!r}, mode={self.mode!r})"
        )


class OsHandler:
    """The host-side ``os=`` callback object (phase P3)."""

    def __init__(self, *args: object, **kwargs: object) -> None:
        del args, kwargs
        raise NotImplementedError("os= callbacks arrive in phase P3 (sandbox boundaries)")


__all__ = [
    "NOT_HANDLED",
    "AsyncFunctionSnapshot",
    "AsyncFutureSnapshot",
    "AsyncNameLookupSnapshot",
    "ClassInstance",
    "ClassType",
    "CollectStreams",
    "CollectString",
    "ExcType",
    "Frame",
    "FunctionSnapshot",
    "FutureSnapshot",
    "Monty",
    "MontyComplete",
    "MontyConfigurationError",
    "MontyConnectError",
    "MontyConversionError",
    "MontyCrashedError",
    "MontyDisconnectError",
    "MontyError",
    "MontyRefusedError",
    "MontyRuntimeError",
    "MontySession",
    "MontyShutdown",
    "MontySyntaxError",
    "MontyTypingError",
    "MountDir",
    "NameLookupSnapshot",
    "OsHandler",
    "ResourceLimits",
    "SourceRange",
    "__version__",
]
