"""The persistent CPython kernel for ``run_python``.

Run as ``python kernel.py``. It speaks newline-delimited JSON on its original stdin/stdout
(detached at startup) and runs cells as real Python in one persistent namespace on one
asyncio event loop. There is no capability allowlist: the kernel is a normal Python process
with the user's filesystem, network and subprocess access. Host tools are async callables
that round-trip through the host over the same protocol.
"""

from __future__ import annotations

import ast
import asyncio
import base64
import builtins
import contextlib
import ctypes
import inspect
import json
import linecache
import os
import pickle
import sys
import threading
import time
import traceback
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import render  # noqa: E402  # ty: ignore[import-not-found]

MAX_STORE_VALUE_CHARS = 256 * 1024
MAX_STORE_TOTAL_CHARS = 1024 * 1024
SNAPSHOT_VALUE_BYTES = 16 * 1024 * 1024
_MISSING = object()
_KERNEL_FILES = {__file__, str(Path(__file__).resolve()), render.__file__}


class _ExitCell(BaseException):
    """``exit()`` ended the cell early and successfully."""


class _ToolLimit(BaseException):
    """The program exceeded its tool-call budget."""


class _Channel:
    def __init__(self, in_fd: int, out_fd: int) -> None:
        self._reader = os.fdopen(in_fd, "r", encoding="utf-8", errors="replace", buffering=1)
        self._out_fd = out_fd
        self._lock = threading.Lock()
        self.closed = False

    def send(self, frame: dict[str, Any]) -> None:
        data = (json.dumps(frame, default=str) + "\n").encode("utf-8", "replace")
        with self._lock:
            if self.closed:
                return
            try:
                os.write(self._out_fd, data)
            except OSError:
                self.closed = True

    def recv(self) -> str | None:
        line = self._reader.readline()
        return line if line else None


def _pump_output(read_fd: int, channel: _Channel) -> None:
    """Forward everything written to fd 1/2 (prints, subprocesses) to the host."""
    import codecs

    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    try:
        while True:
            chunk = os.read(read_fd, 65536)
            if not chunk:
                break
            text = decoder.decode(chunk)
            if text:
                channel.send({"event": "output", "text": text})
    except OSError:
        pass
    finally:
        with contextlib.suppress(OSError):
            os.close(read_fd)


def _internal_frame(frame: traceback.FrameSummary) -> bool:
    filename = frame.filename or ""
    if filename in _KERNEL_FILES:
        return True
    return "asyncio" in filename and "site-packages" not in filename


def _format_exception(exc: BaseException) -> str:
    try:
        te = traceback.TracebackException.from_exception(exc)
    except Exception:  # noqa: BLE001 - formatting must always answer
        return f"{type(exc).__name__}: {exc}"

    def trim(item: traceback.TracebackException) -> None:
        item.stack = traceback.StackSummary.from_list(
            [frame for frame in item.stack if not _internal_frame(frame)]
        )
        if item.__cause__ is not None:
            trim(item.__cause__)
        if item.__context__ is not None and item.__context__ is not item.__cause__:
            trim(item.__context__)

    trim(te)
    return "".join(te.format())


class Kernel:
    def __init__(self, channel: _Channel) -> None:
        self.channel = channel
        self.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self.loop)
        self.ns: dict[str, Any] = {
            "__name__": "__main__",
            "__doc__": None,
            "__builtins__": builtins,
            "__package__": None,
            "__spec__": None,
        }
        self.injected: set[str] = set()
        self._injected_ids: dict[str, int] = {}
        self.tool_names: list[str] = []
        self._tool_counts: dict[str, int] = {}
        self._limits: dict[str, Any] = {}
        self._catalog: list[dict[str, Any]] = []
        self._provenance: dict[str, str] = {}
        self._cell_label = ""
        self._store: dict[str, Any] = {}
        self._store_writes: dict[str, Any] = {"set": {}, "delete": []}
        self._images: list[dict[str, Any]] = []
        self._texts: list[str] = []
        self._pending_calls: dict[int, asyncio.Future[Any]] = {}
        self._call_seq = 0
        self._current_task: asyncio.Task[Any] | None = None
        self._running = False
        self._interrupt_requested = False
        self._main_ident = threading.get_ident()
        self._install_helpers()

    # -- helpers exposed to programs ---------------------------------------

    def _install_helpers(self) -> None:
        def state() -> None:
            rows = self.rows()
            text = render.table(rows)
            if text:
                print(text)

        def vars_(obj: object = _MISSING) -> Any:
            if obj is not _MISSING:
                return builtins.vars(obj)
            state()
            return None

        def dir_(obj: object = _MISSING) -> Any:
            if obj is not _MISSING:
                return builtins.dir(obj)
            state()
            return None

        def reset(*names: str) -> list[str]:
            return self.drop(*names)

        def find_tool(query: object = "", limit: int = 5, page: int = 0) -> str:
            if isinstance(query, dict):
                return render.search_catalog(
                    self._catalog,
                    str(query.get("query") or ""),
                    limit=int(query.get("limit") or limit),
                    page=int(query.get("page") or page),
                )
            return render.search_catalog(self._catalog, str(query or ""), limit=limit, page=page)

        def api(target: object = None) -> str:
            return render.api_catalog(self._catalog, target)

        def describe_tool_global(name: object) -> str:
            return render.describe_tool(self._catalog, name)

        def describe_namespace(name: object) -> str:
            return render.describe_namespace(self._catalog, name)

        def text(value: object) -> None:
            rendered = value if isinstance(value, str) else _json_text(value)
            self._texts.append(rendered)

        def image(ref: object) -> None:
            self._images.append(_image_item(ref))

        def store(key: str, value: object = _MISSING) -> None:
            if not isinstance(key, str) or not key:
                raise ValueError("store(key, value) needs a non-empty string key")
            if value is _MISSING:
                self._store_writes["delete"].append(key)
                self._store_writes["set"].pop(key, None)
                self._store.pop(key, None)
                return
            payload = json.dumps(value, ensure_ascii=False, default=str)
            if len(payload) > MAX_STORE_VALUE_CHARS:
                raise ValueError(
                    f"store({key!r}) value has {len(payload)} characters of JSON, more than "
                    f"the limit of {MAX_STORE_VALUE_CHARS}."
                )
            merged = dict(self._store)
            merged[key] = value
            total = sum(len(json.dumps(v, default=str)) for v in merged.values())
            if total > MAX_STORE_TOTAL_CHARS:
                raise ValueError(
                    f"store is full: stored values would exceed {MAX_STORE_TOTAL_CHARS} "
                    "characters of JSON. Delete keys with store(key)."
                )
            self._store = merged
            self._store_writes["set"][key] = value
            if key in self._store_writes["delete"]:
                self._store_writes["delete"].remove(key)

        def load(key: str) -> Any:
            if key not in self._store:
                return None
            return json.loads(json.dumps(self._store[key], default=str))

        def exit_() -> None:
            raise _ExitCell()

        self._state = state
        helpers: dict[str, Any] = {
            "state": state,
            "vars": vars_,
            "dir": dir_,
            "whos": state,
            "reset": reset,
            "find_tool": find_tool,
            "tool_search": find_tool,
            "search_tools": find_tool,
            "api": api,
            "searchTools": find_tool,
            "describeTool": describe_tool_global,
            "describeNamespace": describe_namespace,
            "text": text,
            "image": image,
            "store": store,
            "load": load,
            "exit": exit_,
        }
        for name, value in helpers.items():
            self.ns[name] = value
            self.injected.add(name)
        self.ns["_"] = None
        self.injected.add("_")
        self._search_helper = self._catalog_search
        self._bind_tools([])

    def _refresh_search_binding(self) -> None:
        # A concrete tool named ``search`` shadows the catalog search builtin.
        if "search" in self.tool_names:
            return
        self.ns["search"] = self._search_helper
        self.injected.add("search")
        self._injected_ids["search"] = id(self._search_helper)

    def _catalog_search(self, query: object = "", limit: int = 5, page: int = 0) -> str:
        if isinstance(query, dict):
            return render.search_catalog(
                self._catalog,
                str(query.get("query") or ""),
                limit=int(query.get("limit") or limit),
                page=int(query.get("page") or page),
            )
        return render.search_catalog(self._catalog, str(query or ""), limit=limit, page=page)

    def _make_tool_caller(self, name: str) -> Callable[..., Any]:
        async def call_tool(**kwargs: Any) -> Any:
            return await self._call_tool(name, kwargs)

        call_tool.__name__ = name.replace(".", "_")
        return call_tool

    def _bind_tools(self, tools: list[dict[str, Any]]) -> None:
        for old in self.tool_names:
            self.ns.pop(old, None)
            self.injected.discard(old)
        self.ns.pop("tools", None)
        self.injected.discard("tools")
        self.tool_names = []
        module = types.ModuleType("tools")
        descriptions: list[dict[str, str]] = []
        for entry in tools:
            name = str(entry.get("name") or "")
            if not name:
                continue
            parts = name.split(".")
            if any(not part.isidentifier() for part in parts):
                continue
            caller = self._make_tool_caller(name)
            node = module
            for part in parts[:-1]:
                child = getattr(node, part, None)
                if not isinstance(child, types.ModuleType):
                    child = types.ModuleType(f"tools.{part}")
                    setattr(node, part, child)
                node = child
            setattr(node, parts[-1], caller)
            if len(parts) == 1:
                self.ns[parts[0]] = caller
                self.injected.add(parts[0])
            self.tool_names.append(parts[0] if len(parts) == 1 else name)
            descriptions.append({"name": name, "description": str(entry.get("description") or "")})
        self.ns["tools"] = module
        self.injected.add("tools")
        self.ns["ALL_TOOLS"] = descriptions
        self.injected.add("ALL_TOOLS")
        self._refresh_search_binding()
        self._snapshot_injected()

    async def _call_tool(self, name: str, kwargs: dict[str, Any]) -> Any:
        self._tool_counts[name] = self._tool_counts.get(name, 0) + 1
        total = sum(self._tool_counts.values())
        limit = self._limits.get("max_tool_calls")
        if isinstance(limit, int) and limit > 0 and total > limit:
            raise _ToolLimit(self._histogram(), limit)
        call_id = self._call_seq
        self._call_seq += 1
        future: asyncio.Future[Any] = self.loop.create_future()
        self._pending_calls[call_id] = future
        self.channel.send({"event": "tool_call", "id": call_id, "name": name, "args": kwargs})
        try:
            reply = await future
        finally:
            self._pending_calls.pop(call_id, None)
        if not reply.get("ok"):
            raise RuntimeError(str(reply.get("error") or f"{name} failed"))
        return reply.get("value")

    def _histogram(self) -> str:
        return ", ".join(
            f"{name} x {count}"
            for name, count in sorted(self._tool_counts.items(), key=lambda kv: (-kv[1], kv[0]))
        )

    def _resolve_tool(self, call_id: int, msg: dict[str, Any]) -> None:
        future = self._pending_calls.get(call_id)
        if future is not None and not future.done():
            future.set_result(msg)

    # -- namespace inspection ---------------------------------------------

    def _is_injected(self, name: str) -> bool:
        if name not in self.injected:
            return False
        return id(self.ns.get(name)) == self._injected_ids.get(name)

    def _snapshot_injected(self) -> None:
        for name in self.injected:
            if name in self.ns:
                self._injected_ids[name] = id(self.ns[name])

    def public_names(self) -> list[str]:
        return sorted(
            name
            for name in self.ns
            if name != "_" and not name.startswith("__") and not self._is_injected(name)
        )

    def rows(self) -> list[dict[str, Any]]:
        provenance = self._provenance
        label = self._cell_label
        return [
            render.describe(name, self.ns[name], cell=provenance.get(name) or label)
            for name in self.public_names()
        ]

    def _public_ids(self) -> dict[str, int]:
        return {name: id(self.ns[name]) for name in self.public_names()}

    def drop(self, *names: str) -> list[str]:
        dropped: list[str] = []
        targets = list(names) if names else self.public_names()
        for name in targets:
            if name not in self.ns or self._is_injected(name):
                continue
            self.ns.pop(name, None)
            dropped.append(name)
        return dropped

    # -- dispatch ----------------------------------------------------------

    def serve(self) -> None:
        def reader() -> None:
            while True:
                line = self.channel.recv()
                if line is None:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                self._dispatch(msg)
            self.loop.call_soon_threadsafe(self._shutdown)

        threading.Thread(target=reader, daemon=True).start()
        try:
            self.loop.run_forever()
        finally:
            with contextlib.suppress(Exception):
                self.loop.close()

    def _dispatch(self, msg: dict[str, Any]) -> None:
        op = msg.get("op")
        if op == "tool_result":
            self.loop.call_soon_threadsafe(self._resolve_tool, int(msg.get("id", -1)), msg)
        elif op == "execute":
            self.loop.call_soon_threadsafe(self._start_execute, msg)
        elif op == "interrupt":
            self._interrupt()
        elif op == "drop":
            self.loop.call_soon_threadsafe(self._drop_op, msg)
        elif op == "state":
            self.loop.call_soon_threadsafe(self._state_op, msg)
        elif op == "snapshot":
            self.loop.call_soon_threadsafe(self._snapshot_op, msg)
        elif op == "restore":
            self.loop.call_soon_threadsafe(self._restore_op, msg)
        elif op == "shutdown":
            self.loop.call_soon_threadsafe(self._shutdown)

    def _shutdown(self) -> None:
        self.channel.send({"event": "bye"})
        self.loop.stop()

    def _start_execute(self, msg: dict[str, Any]) -> None:
        self._current_task = self.loop.create_task(self._handle_execute(msg))

    def _interrupt(self) -> None:
        if not self._running:
            return
        self._interrupt_requested = True
        task = self._current_task
        if task is not None:
            self.loop.call_soon_threadsafe(task.cancel)
        with contextlib.suppress(Exception):
            ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(self._main_ident), ctypes.py_object(KeyboardInterrupt)
            )

    # -- request handlers --------------------------------------------------

    def _configure(self, msg: dict[str, Any]) -> None:
        self._limits = dict(msg.get("limits") or {})
        self._provenance = dict(msg.get("provenance") or {})
        self._cell_label = str(msg.get("label") or "")
        self._catalog = list(msg.get("catalog") or [])
        self._store = dict(msg.get("store") or {})
        self._store_writes = {"set": {}, "delete": []}
        self._images = []
        self._texts = []
        tools = list(msg.get("tools") or [])
        names = [str(entry.get("name") or "") for entry in tools]
        if names != self.tool_names:
            self._bind_tools(tools)
        else:
            self._refresh_search_binding()
        self._apply_memory_limit(msg.get("limits") or {})

    def _apply_memory_limit(self, limits: dict[str, Any]) -> None:
        mb = limits.get("memory_limit_mb")
        if not isinstance(mb, (int, float)) or mb <= 0:
            return
        try:
            import resource

            limit = int(mb) * 1024 * 1024
            soft, hard = resource.getrlimit(resource.RLIMIT_AS)
            if soft != resource.RLIM_INFINITY and soft <= limit:
                return
            if hard != resource.RLIM_INFINITY and hard < limit:
                limit = hard
            resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
        except Exception:  # noqa: BLE001, S110 - a platform without rlimit runs unbounded
            pass

    async def _handle_execute(self, msg: dict[str, Any]) -> None:
        request_id = msg.get("id")
        source = str(msg.get("code") or "")
        filename = str(msg.get("filename") or f"<cell:c{msg.get('cell', 1)}>")
        self._configure(msg)
        self._interrupt_requested = False
        self._tool_counts = {}
        self._call_seq = 0
        self._running = True
        before_ids = self._public_ids()
        before_ns = dict(self.ns)
        started = time.perf_counter()
        payload: dict[str, Any] = {"event": "result", "id": request_id, "ok": False}
        try:
            tree = ast.parse(source, filename, "exec")
            last_expr: ast.Expression | None = None
            last_stmt = tree.body[-1] if tree.body else None
            if isinstance(last_stmt, ast.Expr):
                tree.body.pop()
                last_expr = ast.Expression(last_stmt.value)
            linecache.cache[filename] = (
                len(source),
                None,
                source.splitlines(keepends=True),
                filename,
            )
            body_code = compile(
                tree, filename, "exec", flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT, dont_inherit=True
            )
            tail_code = (
                compile(
                    last_expr,
                    filename,
                    "eval",
                    flags=ast.PyCF_ALLOW_TOP_LEVEL_AWAIT,
                    dont_inherit=True,
                )
                if last_expr is not None
                else None
            )
            result = eval(body_code, self.ns)
            if inspect.isawaitable(result):
                await result
            value: Any = None
            if tail_code is not None:
                value = eval(tail_code, self.ns)
                if inspect.isawaitable(value):
                    value = await value
            self.ns["_"] = value
            payload.update(
                {
                    "ok": True,
                    "display": _display(value),
                    "structured": _jsonable(value),
                    "interrupted": False,
                }
            )
        except _ExitCell:
            payload.update({"ok": True, "display": "", "structured": None, "interrupted": False})
        except _ToolLimit as exc:
            self._restore(before_ns)
            payload.update(
                {
                    "ok": False,
                    "error": {
                        "exc_type": "ToolCallLimitExceeded",
                        "message": f"tool call limit reached ({exc.args[1]}): {exc.args[0]}",
                        "traceback": "",
                    },
                    "interrupted": False,
                }
            )
        except BaseException as exc:  # noqa: BLE001 - every failure is data for the host
            self._restore(before_ns)
            interrupted = self._interrupt_requested or isinstance(
                exc, (KeyboardInterrupt, asyncio.CancelledError)
            )
            if interrupted:
                payload.update(
                    {
                        "ok": False,
                        "error": {
                            "exc_type": "KeyboardInterrupt",
                            "message": "you stopped this run",
                            "traceback": _format_exception(exc),
                        },
                        "interrupted": True,
                    }
                )
            elif isinstance(exc, SyntaxError):
                payload.update(
                    {
                        "ok": False,
                        "error": {
                            "exc_type": "SyntaxError",
                            "message": str(exc.msg),
                            "traceback": _format_exception(exc),
                        },
                        "interrupted": False,
                    }
                )
            else:
                payload.update(
                    {
                        "ok": False,
                        "error": {
                            "exc_type": type(exc).__name__,
                            "message": str(exc),
                            "traceback": _format_exception(exc),
                        },
                        "interrupted": False,
                    }
                )
        finally:
            self._running = False
            self._interrupt_requested = False
            self._current_task = None
        after_ids = self._public_ids()
        added = sorted(name for name in after_ids if name not in before_ids)
        changed = sorted(
            name
            for name in after_ids
            if name in before_ids and after_ids[name] != before_ids[name]
        )
        removed = sorted(name for name in before_ids if name not in after_ids)
        payload.update(
            {
                "added": added,
                "changed": changed,
                "removed": removed,
                "names": self.public_names(),
                "rows": self.rows(),
                "output": "".join(self._texts),
                "store_writes": self._store_writes,
                "images": self._images,
                "duration_ms": int((time.perf_counter() - started) * 1000),
            }
        )
        self.channel.send(payload)

    def _restore(self, before_ns: dict[str, Any]) -> None:
        self.ns.clear()
        self.ns.update(before_ns)

    def _drop_op(self, msg: dict[str, Any]) -> None:
        dropped = self.drop(*[str(name) for name in msg.get("names") or []])
        self.channel.send({"event": "dropped", "id": msg.get("id"), "dropped": dropped})

    def _state_op(self, msg: dict[str, Any]) -> None:
        self._provenance = dict(msg.get("provenance") or self._provenance)
        self.channel.send(
            {
                "event": "state",
                "id": msg.get("id"),
                "names": self.public_names(),
                "rows": self.rows(),
            }
        )

    def _snapshot_op(self, msg: dict[str, Any]) -> None:
        items: dict[str, str] = {}
        skipped: list[str] = []
        for name in self.public_names():
            try:
                data = pickle.dumps(self.ns[name])
            except Exception:  # noqa: BLE001 - unpicklable values are skipped, not fatal
                skipped.append(name)
                continue
            if len(data) > SNAPSHOT_VALUE_BYTES:
                skipped.append(name)
                continue
            items[name] = base64.b64encode(data).decode("ascii")
        self.channel.send(
            {
                "event": "snapshot",
                "id": msg.get("id"),
                "ok": True,
                "items": items,
                "skipped": skipped,
            }
        )

    def _restore_op(self, msg: dict[str, Any]) -> None:
        restored: list[str] = []
        failed: list[str] = []
        for name, encoded in (msg.get("items") or {}).items():
            try:
                self.ns[name] = pickle.loads(base64.b64decode(encoded))
            except Exception:  # noqa: BLE001 - a corrupt value is reported, not fatal
                failed.append(name)
                continue
            restored.append(name)
        self.channel.send(
            {
                "event": "restored",
                "id": msg.get("id"),
                "ok": True,
                "restored": sorted(restored),
                "failed": sorted(failed),
            }
        )


def _display(value: Any) -> str:
    if isinstance(value, str):
        return value
    try:
        return json.dumps(value, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        return repr(value)


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        return json.loads(json.dumps(value, default=str))
    except (TypeError, ValueError):
        return str(value)


def _json_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    return _display(value)


def _image_item(ref: Any) -> dict[str, Any]:
    if isinstance(ref, str):
        if ref.startswith("data:"):
            header, _, data = ref.partition(",")
            mime = header[5:].split(";", 1)[0] or "image/png"
            return {"type": "image", "data": data, "mime_type": mime}
        raise ValueError("image() needs a base64 data: URL or an image block")
    if isinstance(ref, dict):
        data = ref.get("data") or ref.get("image_url") or ""
        mime = ref.get("mimeType") or ref.get("mime_type") or "image/png"
        if isinstance(data, dict):
            data = data.get("url", "")
        if isinstance(data, str) and data.startswith("data:"):
            return _image_item(data)
        if isinstance(data, str) and data:
            return {"type": "image", "data": data, "mime_type": mime}
    raise ValueError("image() needs a base64 data: URL or an image block")


def main() -> None:
    proto_in = os.dup(0)
    proto_out = os.dup(1)
    out_r, out_w = os.pipe()
    os.dup2(out_w, 1)
    os.dup2(out_w, 2)
    os.close(out_w)
    sys.stdout = os.fdopen(1, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False)
    sys.stderr = os.fdopen(2, "w", encoding="utf-8", errors="replace", buffering=1, closefd=False)
    channel = _Channel(proto_in, proto_out)
    threading.Thread(target=_pump_output, args=(out_r, channel), daemon=True).start()
    kernel = Kernel(channel)
    channel.send({"event": "ready", "pid": os.getpid(), "python": sys.version.split()[0]})
    kernel.serve()


if __name__ == "__main__":
    main()
