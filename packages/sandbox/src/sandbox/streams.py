"""Print sinks: ``CollectStreams`` keeps labelled fragments, ``CollectString`` keeps flat text."""

from __future__ import annotations

from collections.abc import Callable
from typing import Literal

DEFAULT_MAX_PRINT_COLLECT_BYTES = 10 * 1024 * 1024
COLLECT_STREAMS_ENTRY_OVERHEAD = 64

StreamName = Literal["stdout", "stderr"]


class _CollectLimitError(Exception):
    pass


class CollectStreams:
    """Records printed fragments as ``(stream, text)`` tuples.

    Pass an instance as ``print_callback`` to share one collector across a whole run. Reading
    ``.output`` copies the current buffer without draining it.
    """

    __slots__ = ("_charged", "_max_bytes", "_output")

    def __init__(self, max_bytes: int | None = DEFAULT_MAX_PRINT_COLLECT_BYTES) -> None:
        self._output: list[tuple[StreamName, str]] = []
        self._charged = 0
        self._max_bytes = max_bytes

    @property
    def output(self) -> list[tuple[StreamName, str]]:
        return list(self._output)

    def _write(self, stream: StreamName, text: str) -> None:
        charge = len(text.encode()) + COLLECT_STREAMS_ENTRY_OVERHEAD
        if self._max_bytes is not None and self._charged + charge > self._max_bytes:
            raise _CollectLimitError(f"print output exceeded max_bytes ({self._max_bytes})")
        self._output.append((stream, text))
        self._charged += charge

    def __repr__(self) -> str:
        return f"CollectStreams(output={self.output!r})"


class CollectString:
    """Records printed fragments into one concatenated string, with no stream labels."""

    __slots__ = ("_max_bytes", "_output")

    def __init__(self, max_bytes: int | None = DEFAULT_MAX_PRINT_COLLECT_BYTES) -> None:
        self._output = ""
        self._max_bytes = max_bytes

    @property
    def output(self) -> str:
        return self._output

    def _write(self, stream: StreamName, text: str) -> None:
        del stream
        if (
            self._max_bytes is not None
            and len(self._output.encode()) + len(text.encode()) > self._max_bytes
        ):
            raise _CollectLimitError(f"print output exceeded max_bytes ({self._max_bytes})")
        self._output += text

    def __repr__(self) -> str:
        return f"CollectString(output={self.output!r})"


class StdoutSink:
    """Default sink: fragments go to the host process's stdout/stderr."""

    __slots__ = ()

    def _write(self, stream: StreamName, text: str) -> None:
        import sys

        target = sys.stderr if stream == "stderr" else sys.stdout
        target.write(text)
        target.flush()


class CallbackSink:
    """Forwards each ``(stream, text)`` fragment to a host callable."""

    __slots__ = ("_callback",)

    def __init__(self, callback: Callable[..., object]) -> None:
        self._callback = callback

    def _write(self, stream: StreamName, text: str) -> None:
        self._callback(stream, text)


PrintSink = CollectStreams | CollectString | StdoutSink | CallbackSink


def make_sink(print_callback: object) -> PrintSink:
    """Resolve a ``print_callback=`` argument into a sink, rejecting bad values eagerly."""
    if print_callback is None:
        return StdoutSink()
    if isinstance(print_callback, CollectStreams | CollectString):
        return print_callback
    if callable(print_callback):
        return CallbackSink(print_callback)
    raise TypeError(
        "print_callback must be a callable, CollectStreams(), CollectString(), or None"
    )
