"""Host-side async client for the CPython kernel process."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sys
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

KERNEL_PATH = Path(__file__).with_name("kernel.py")
_LINE_LIMIT = 16 * 1024 * 1024


class KernelError(RuntimeError):
    """The kernel could not start, died, or answered with a protocol failure."""


ToolHandler = Callable[[str, dict[str, Any]], Awaitable[Any]]
OutputHandler = Callable[[str], None]


class KernelClient:
    """One kernel process, with request multiplexing and host tool callbacks."""

    def __init__(
        self,
        *,
        cwd: str | None = None,
        tool_handler: ToolHandler | None = None,
        on_output: OutputHandler | None = None,
    ) -> None:
        self._cwd = cwd
        self._tool_handler = tool_handler
        self._on_output = on_output
        self._proc: asyncio.subprocess.Process | None = None
        self._reader: asyncio.Task[None] | None = None
        self._stderr_reader: asyncio.Task[None] | None = None
        self._write_lock = asyncio.Lock()
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}
        self._seq = 0
        self._ready = asyncio.Event()
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stderr_tail: list[str] = []
        self._closed = False

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.returncode is None

    def reset_loop_state(self) -> None:
        """Rebind asyncio primitives after the client's event loop was replaced."""
        self._write_lock = asyncio.Lock()
        self._ready = asyncio.Event()
        self._pending = {}
        self._tasks = set()

    async def start(self) -> None:
        if self.alive:
            return
        self._closed = False
        env = dict(os.environ)
        env["PYTHONUNBUFFERED"] = "1"
        env.pop("PYTHONSTARTUP", None)
        self._proc = await asyncio.create_subprocess_exec(
            sys.executable,
            str(KERNEL_PATH),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=self._cwd or None,
            env=env,
            limit=_LINE_LIMIT,
        )
        self._reader = asyncio.create_task(self._read_loop())
        self._stderr_reader = asyncio.create_task(self._read_stderr())
        try:
            await asyncio.wait_for(self._ready.wait(), timeout=30.0)
        except TimeoutError:
            await self.close()
            raise KernelError("the Python kernel did not start in time") from None

    async def _read_stderr(self) -> None:
        proc = self._proc
        if proc is None or proc.stderr is None:
            return
        while True:
            line = await proc.stderr.readline()
            if not line:
                break
            text = line.decode("utf-8", "replace")
            self._stderr_tail.append(text)
            del self._stderr_tail[:-20]

    def _fail_pending(self, message: str) -> None:
        for future in self._pending.values():
            if not future.done():
                future.set_exception(KernelError(message))
        self._pending.clear()
        self._ready.clear()

    async def _read_loop(self) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        while True:
            line = await proc.stdout.readline()
            if not line:
                break
            try:
                frame = json.loads(line.decode("utf-8", "replace"))
            except json.JSONDecodeError:
                continue
            event = frame.get("event")
            if event == "ready":
                self._ready.set()
            elif event == "output":
                if self._on_output is not None:
                    self._on_output(str(frame.get("text") or ""))
            elif event == "tool_call":
                task = asyncio.create_task(self._handle_tool_call(frame))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)
            else:
                request_id = frame.get("id")
                future = (
                    self._pending.pop(int(request_id), None) if request_id is not None else None
                )
                if future is not None and not future.done():
                    future.set_result(frame)
        tail = "".join(self._stderr_tail).strip()
        message = "the Python kernel exited" + (f": {tail}" if tail else "")
        self._fail_pending(message)

    async def _handle_tool_call(self, frame: dict[str, Any]) -> None:
        call_id = frame.get("id")
        name = str(frame.get("name") or "")
        args = frame.get("args") or {}
        if not isinstance(args, dict):
            args = {}
        if self._tool_handler is None:
            await self._reply(
                call_id, ok=False, error=f"tool {name} is not available in this session"
            )
            return
        try:
            value = await self._tool_handler(name, args)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - tool failures are data for the program
            await self._reply(call_id, ok=False, error=str(exc))
            return
        await self._reply(call_id, ok=True, value=value)

    async def _reply(self, call_id: Any, *, ok: bool, value: Any = None, error: str = "") -> None:
        frame: dict[str, Any] = {"op": "tool_result", "id": call_id, "ok": ok}
        if ok:
            try:
                frame["value"] = json.loads(json.dumps(value, default=str))
            except (TypeError, ValueError):
                frame["value"] = str(value)
        else:
            frame["error"] = error
        await self._write(frame)

    async def _write(self, frame: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or proc.returncode is not None:
            raise KernelError("the Python kernel is not running")
        data = (json.dumps(frame, default=str) + "\n").encode("utf-8")
        async with self._write_lock:
            try:
                proc.stdin.write(data)
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError) as exc:
                raise KernelError("the Python kernel is not running") from exc

    def _next_id(self) -> int:
        self._seq += 1
        return self._seq

    async def request(self, op: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.alive:
            await self.start()
        request_id = self._next_id()
        frame = {"op": op, "id": request_id, **(payload or {})}
        future: asyncio.Future[dict[str, Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._write(frame)
        except Exception:
            self._pending.pop(request_id, None)
            raise
        return await future

    async def execute(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self.request("execute", payload)

    async def drop(self, names: list[str]) -> list[str]:
        if not self.alive or not names:
            return []
        reply = await self.request("drop", {"names": names})
        return list(reply.get("dropped") or [])

    async def state(self, provenance: dict[str, str] | None = None) -> dict[str, Any]:
        return await self.request("state", {"provenance": provenance or {}})

    async def snapshot(self) -> dict[str, Any]:
        return await self.request("snapshot", {})

    async def restore(self, items: dict[str, str]) -> dict[str, Any]:
        return await self.request("restore", {"items": items})

    async def interrupt(self) -> None:
        if not self.alive:
            return
        with contextlib.suppress(Exception):
            await self._write({"op": "interrupt"})

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        proc = self._proc
        if proc is not None and proc.returncode is None:
            with contextlib.suppress(Exception):
                if proc.stdin is not None:
                    proc.stdin.write((json.dumps({"op": "shutdown"}) + "\n").encode("utf-8"))
                    await proc.stdin.drain()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            if proc.returncode is None:
                with contextlib.suppress(Exception):
                    proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), timeout=2.0)
        for task in [self._reader, self._stderr_reader, *self._tasks]:
            if task is not None and not task.done():
                task.cancel()
        self._proc = None
        self._ready.clear()
        self._fail_pending("the Python kernel was closed")


__all__ = ["KernelClient", "KernelError"]
