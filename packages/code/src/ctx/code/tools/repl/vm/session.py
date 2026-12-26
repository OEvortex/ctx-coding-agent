"""A persistent namespace over one CPython kernel: the cell model behind ``run_python``.

A :class:`Session` owns one kernel process for as long as a conversation lasts, so a name
defined in one call is still there in the next. It keeps the notebook view the tool shows
the model — cells, named cells with provenance, the short ``state:`` footer — while the
kernel does the real Python work.
"""

from __future__ import annotations

import asyncio
import contextlib
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

from ctx.code.tools.repl.tools import ToolHooks, ToolInvocation, ToolOutcome, ToolSpec
from ctx.code.tools.repl.vm.client import KernelClient, KernelError

HISTORY_CHARS = 2_000
LISTED_NAMES = 6
PREVIEW_CHARS = 80
_CALLABLE_NAMES = ("function", "builtin_function_or_method", "method", "builtin")


@dataclass(slots=True)
class Limits:
    """Budgets for one run. The clock is the wall; the rest bound side effects."""

    seconds: float = 300.0
    max_steps: int = 0
    max_tool_calls: int = 40
    max_output: int = 64_000
    max_depth: int = 120
    max_sleep: float = 10.0


@dataclass(slots=True)
class Cell:
    """One call into the session, as the transcript of a notebook would keep it."""

    id: int
    code: str
    status: str
    error: str
    value_preview: str
    added: list[str]
    changed: list[str]
    duration_ms: int
    name: str = ""
    output: str = ""
    import_ms: int = 0

    @property
    def label(self) -> str:
        return f"cell:{self.name}" if self.name else f"c{self.id}"


@dataclass(slots=True)
class RunResult:
    """What one kernel execution returned, in the shape the tool renders."""

    ok: bool
    display: str = ""
    structured: Any = None
    error: dict[str, Any] | None = None
    added: list[str] = field(default_factory=list)
    changed: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)
    names: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    output: str = ""
    images: list[dict[str, Any]] = field(default_factory=list)
    interrupted: bool = False
    timed_out: bool = False
    hard_timeout: bool = False
    duration_ms: int = 0
    store_writes: dict[str, Any] = field(default_factory=dict)
    label: str = ""


class Session:
    """One kernel, one namespace, many runs."""

    def __init__(
        self,
        *,
        tools: dict[str, ToolSpec] | None = None,
        limits: Limits | None = None,
        cwd: str | None = None,
        hooks: ToolHooks | None = None,
        catalog: list[dict[str, Any]] | None = None,
        max_cells: int = 200,
    ) -> None:
        self.limits = limits or Limits()
        self._tool_specs: dict[str, ToolSpec] = dict(tools or {})
        self._hooks = hooks
        self._catalog = list(catalog or [])
        self.max_cells = max_cells
        self.write: Any = None
        self._cells: list[Cell] = []
        self._next_id = 1
        self._owner: dict[str, str] = {}
        self._cell_sources: dict[str, str] = {}
        self._store: dict[str, Any] = {}
        self._output_parts: list[str] = []
        self._output = ""
        self._names: list[str] = []
        self._rows: list[dict[str, Any]] = []
        self._evicted: list[str] = []
        self._last_error = ""
        self._run_id = ""
        self._tool_seq = 0
        self.approved_packages: list[str] = []
        self._bg_loop: asyncio.AbstractEventLoop | None = None
        self._bg_thread: threading.Thread | None = None
        self._client = KernelClient(
            cwd=cwd, tool_handler=self._handle_tool, on_output=self._on_output
        )
        # Warm the kernel now so the first program does not pay process startup.
        self._schedule(self._client.start())

    # -- configuration -----------------------------------------------------

    def rebind(self, tools: dict[str, ToolSpec]) -> None:
        """Replace the tools a program sees without touching the namespace."""
        self._tool_specs = dict(tools)

    def set_hooks(self, hooks: ToolHooks | None) -> None:
        self._hooks = hooks

    def set_catalog(self, entries: list[dict[str, Any]]) -> None:
        self._catalog = list(entries)

    def _ensure_bg(self) -> asyncio.AbstractEventLoop:
        if self._bg_loop is None:
            self._bg_loop = asyncio.new_event_loop()
            self._client.reset_loop_state()
            self._bg_thread = threading.Thread(
                target=self._bg_loop.run_forever, daemon=True, name="run-python-vm"
            )
            self._bg_thread.start()
        return self._bg_loop

    def _submit(self, coro: Any) -> asyncio.Future[Any]:
        loop = self._ensure_bg()
        return asyncio.wrap_future(asyncio.run_coroutine_threadsafe(coro, loop))

    def _schedule(self, coro: Any) -> None:
        loop = self._ensure_bg()
        future = asyncio.run_coroutine_threadsafe(coro, loop)
        future.add_done_callback(lambda _done: None)

    def stop(self) -> None:
        """Ask the kernel to interrupt the running cell."""
        if self._bg_loop is not None and self._client.alive:
            self._schedule(self._client.interrupt())

    async def close(self) -> None:
        await self._submit(self._client.close())
        loop, self._bg_loop = self._bg_loop, None
        if loop is not None:
            loop.call_soon_threadsafe(loop.stop)

    # -- running ----------------------------------------------------------

    async def run(
        self, code: str, *, cell_name: str | None = None, timeout_s: float | None = None
    ) -> RunResult:
        """Run one cell against the persistent namespace and record it."""
        timeout = float(self.limits.seconds if timeout_s is None else timeout_s)
        self.limits.seconds = timeout
        cell_id = self._next_id
        filename = f"<cell:{cell_name}>" if cell_name else f"<cell:c{cell_id}>"
        label = f"cell:{cell_name}" if cell_name else f"c{cell_id}"
        self._run_id = uuid.uuid4().hex[:8]
        self._tool_seq = 0
        self._output_parts = []
        self._last_error = ""
        self._cell_sources_label = label
        started = time.perf_counter()
        payload: dict[str, Any] = {
            "cell": cell_id,
            "code": code,
            "filename": filename,
            "label": label,
            "tools": self._tool_entries(),
            "catalog": self._catalog,
            "provenance": dict(self._owner),
            "store": self._store,
            "limits": {"max_tool_calls": self.limits.max_tool_calls},
        }
        reply, timed_out, hard_timeout = await self._execute_with_timeout(payload, timeout)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        return self._record(
            reply,
            code=code,
            cell_id=cell_id,
            label=label,
            cell_name=cell_name,
            duration_ms=elapsed_ms,
            timed_out=timed_out,
            hard_timeout=hard_timeout,
        )

    async def _execute_with_timeout(
        self, payload: dict[str, Any], timeout: float
    ) -> tuple[dict[str, Any], bool, bool]:
        task = asyncio.ensure_future(self._submit(self._client.execute(payload)))
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout), False, False
        except TimeoutError:
            self.stop()
            try:
                reply = await asyncio.wait_for(task, 5.0)
                return reply, True, False
            except TimeoutError:
                await self._submit(self._client.close())
                self._owner.clear()
                self._names = []
                self._rows = []
                return (
                    {
                        "ok": False,
                        "timed_out": True,
                        "error": {
                            "exc_type": "TimeoutError",
                            "message": f"your chosen timeout of {timeout:g}s was reached",
                            "traceback": "",
                        },
                        "added": [],
                        "changed": [],
                        "removed": [],
                        "names": [],
                        "rows": [],
                    },
                    True,
                    True,
                )

    def _record(
        self,
        reply: dict[str, Any],
        *,
        code: str,
        cell_id: int,
        label: str,
        cell_name: str | None,
        duration_ms: int,
        timed_out: bool,
        hard_timeout: bool,
    ) -> RunResult:
        ok = bool(reply.get("ok"))
        error = reply.get("error") if not ok else None
        added = list(reply.get("added") or [])
        changed = list(reply.get("changed") or [])
        removed = list(reply.get("removed") or [])
        print_output = "".join(self._output_parts)
        text_output = str(reply.get("output") or "")
        output = print_output + text_output
        self._output = output
        if ok and not hard_timeout:
            for name in (*added, *changed):
                self._owner[name] = label
            for name in removed:
                self._owner.pop(name, None)
            writes = reply.get("store_writes") or {}
            for key in writes.get("delete", []) or []:
                self._store.pop(key, None)
            for key, value in (writes.get("set") or {}).items():
                self._store[key] = value
        self._names = list(reply.get("names") or [])
        self._rows = list(reply.get("rows") or [])
        display = str(reply.get("display") or "")
        if not ok:
            error_type = str((error or {}).get("exc_type") or "Error")
            message = str((error or {}).get("message") or "")
            self._last_error = f"{error_type}: {message}" if message else error_type
        preview = " ".join(display.split())[:PREVIEW_CHARS] if ok else ""
        self._cells.append(
            Cell(
                id=cell_id,
                code=code,
                status="ok" if ok else "error",
                error=self._last_error,
                value_preview=preview,
                added=added,
                changed=changed,
                duration_ms=duration_ms,
                name=cell_name or "",
                output=output,
            )
        )
        self._next_id += 1
        if len(self._cells) > self.max_cells:
            del self._cells[: len(self._cells) - self.max_cells]
        if cell_name is not None and ok:
            self._cell_sources[cell_name] = code
        return RunResult(
            ok=ok,
            display=display,
            structured=reply.get("structured"),
            error=error,
            added=added,
            changed=changed,
            removed=removed,
            names=list(self._names),
            rows=list(self._rows),
            output=output,
            images=list(reply.get("images") or []),
            interrupted=bool(reply.get("interrupted")),
            timed_out=timed_out,
            hard_timeout=hard_timeout,
            duration_ms=duration_ms,
            store_writes=dict(reply.get("store_writes") or {}),
            label=label,
        )

    async def run_cell(self, name: str, code: str | None = None) -> RunResult:
        """Re-run a named cell, optionally replacing its source first."""
        source = self._cell_sources.get(name) if code is None else code
        if source is None:
            raise KeyError(name)
        return await self.run(source, cell_name=name)

    # -- namespace operations ---------------------------------------------

    async def reset(self) -> list[str]:
        """Forget every user name; return the names that were dropped."""
        names = await self._live_names()
        dropped = await self._submit(self._client.drop(names)) if self._client.alive else []
        if self._client.alive:
            for name in dropped:
                self._owner.pop(name, None)
            self._names = [name for name in self._names if name not in set(dropped)]
        self._owner.clear()
        if dropped:
            self._names = []
        return dropped

    async def drop(self, *names: str) -> list[str]:
        """Forget the named user names; builtins and tools are never dropped."""
        if not names or not self._client.alive:
            return []
        dropped = await self._submit(self._client.drop(list(names)))
        for name in dropped:
            self._owner.pop(name, None)
        return dropped

    async def delete_cell(self, name: str) -> list[str]:
        """Forget a named cell and drop the names it defined."""
        self._cell_sources.pop(name, None)
        label = f"cell:{name}"
        owned = sorted(name_ for name_, owner in self._owner.items() if owner == label)
        dropped = await self.drop(*owned) if owned and self._client.alive else []
        self._cells = [cell for cell in self._cells if cell.name != name]
        return dropped

    async def _live_names(self) -> list[str]:
        if not self._client.alive:
            return list(self._names)
        try:
            state = await self._submit(self._client.state(self._owner))
        except KernelError:
            return list(self._names)
        return list(state.get("names") or [])

    def cell_source(self, name: str) -> str | None:
        return self._cell_sources.get(name)

    def named_cells(self) -> dict[str, str]:
        return dict(self._cell_sources)

    def cells(self) -> list[Cell]:
        return list(self._cells)

    def names(self) -> list[str]:
        return sorted(self._names)

    @property
    def rows(self) -> list[dict[str, Any]]:
        return list(self._rows)

    @property
    def output(self) -> str:
        return self._output

    @property
    def evicted(self) -> list[str]:
        return list(self._evicted)

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def steps(self) -> int:
        return 0

    def history(self, *, limit: int = 20) -> str:
        if limit <= 0 or not self._cells:
            return ""
        lines: list[str] = []
        used = 0
        for cell in reversed(self._cells[-limit:]):
            line = _line(cell)
            if lines and used + len(line) + 1 > HISTORY_CHARS:
                break
            lines.append(line)
            used += len(line) + 1
        lines.reverse()
        return "\n".join(lines)

    # -- session parity: save / restore / unload / trim / bindings ----------

    async def save(self) -> dict[str, Any]:
        """Snapshot the namespace as pickled values; unpicklable names are skipped."""
        if not self._client.alive:
            return {"items": {}, "store": dict(self._store), "skipped": []}
        reply = await self._submit(self._client.snapshot())
        return {
            "items": dict(reply.get("items") or {}),
            "store": dict(self._store),
            "skipped": list(reply.get("skipped") or []),
        }

    async def restore(self, state: dict[str, Any]) -> dict[str, Any]:
        """Restore a snapshot made by :meth:`save`."""
        reply = await self._submit(self._client.restore(dict(state.get("items") or {})))
        self._store = dict(state.get("store") or {})
        return {
            "restored": list(reply.get("restored") or []),
            "failed": list(reply.get("failed") or []),
        }

    async def unload(self, names: list[str] | None = None) -> list[str]:
        """Drop the named bindings (or every user binding when omitted)."""
        targets = list(names) if names else await self._live_names()
        return await self.drop(*targets)

    async def trim(self, max_names: int = 40) -> list[str]:
        """Drop the largest bindings until the namespace holds at most ``max_names``."""
        rows = self._rows or []
        if len(rows) <= max_names:
            return []
        victims = sorted(rows, key=lambda row: -int(row.get("size") or 0))
        dropped: list[str] = []
        for row in victims:
            if len(rows) - len(dropped) <= max_names:
                break
            if str(row.get("kind")) == "value":
                dropped.extend(await self.drop(str(row.get("name"))))
        self._evicted.extend(dropped)
        return dropped

    def bindings(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self._rows]

    # -- tools -------------------------------------------------------------

    def _tool_entries(self) -> list[dict[str, str]]:
        return [
            {
                "name": spec.name,
                "description": spec.description,
                "signature": spec.signature or spec.name,
            }
            for spec in self._tool_specs.values()
        ]

    async def _handle_tool(self, name: str, kwargs: dict[str, Any]) -> Any:
        spec = self._tool_specs.get(name)
        if spec is None:
            raise RuntimeError(f"{name} is not available in this session")
        key = f"{self._run_id}:{self._tool_seq}"
        self._tool_seq += 1
        invocation = ToolInvocation(path=name, key=key, args=(), kwargs=kwargs, spec=spec)
        if self._hooks is not None and self._hooks.before is not None:
            value = self._hooks.before(invocation)
            if asyncio.iscoroutine(value):
                await value
        try:
            result = spec.fn(**kwargs)
            if asyncio.iscoroutine(result):
                result = await result
        except asyncio.CancelledError:
            self._after(invocation, ToolOutcome(status="interrupted"))
            raise
        except BaseException as exc:
            self._after(invocation, ToolOutcome(status="failure", error=str(exc)))
            raise
        self._after(invocation, ToolOutcome(status="success", value=result))
        return result

    def _after(self, invocation: ToolInvocation, outcome: ToolOutcome) -> None:
        if self._hooks is None or self._hooks.after is None:
            return
        try:
            result = self._hooks.after(invocation, outcome)
            if asyncio.iscoroutine(result):
                asyncio.get_running_loop().create_task(result)
        except Exception:  # noqa: BLE001, S110 - a trace hook never fails a call
            pass

    def _on_output(self, text: str) -> None:
        self._output_parts.append(text)
        if self.write is not None:
            with contextlib.suppress(Exception):
                self.write(text)


def _line(cell: Cell) -> str:
    parts = [f"c{cell.id} {cell.status}"]
    if cell.name:
        parts[0] += f" ({cell.name})"
    if cell.status != "ok":
        parts.append(cell.error or "error")
        return " · ".join(parts)
    count = max(1, len(cell.code.strip().splitlines()))
    parts.append(f"{count} line" + ("" if count == 1 else "s"))
    if cell.value_preview:
        parts.append(f"-> {cell.value_preview}")
    if cell.added:
        parts.append(f"added {_name_list(cell.added)}")
    if cell.changed:
        parts.append(f"changed {_name_list(cell.changed)}")
    return " · ".join(parts)


def _name_list(names: list[str]) -> str:
    if len(names) <= LISTED_NAMES:
        return ", ".join(names)
    return ", ".join(names[:LISTED_NAMES]) + f", +{len(names) - LISTED_NAMES}"


__all__ = ["Cell", "Limits", "RunResult", "Session"]
