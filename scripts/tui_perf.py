"""Interactive and in-process performance harness for the vx TUI.

Two modes:

* ``--child``  runs the real ctx TUI with a scripted (offline) provider, meant
  to be spawned under a PTY or tmux by a parent driver.
* default      drives the child through a pseudo-terminal with a scripted
  session (idle, typing, streaming, exit) and reports latency, frame rates,
  CPU, and memory; or runs deterministic in-processdraw/typing benchmarks with
  ``--inproc``.

The scripted provider is installed by patching ``ctx.agent.runtime.create_provider``
in the child before the runtime initializes, so no network or API key is needed.
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import fcntl
import json
import os
import pty
import select
import signal
import struct
import sys
import termios
import time
from typing import Any, cast

# ---------------------------------------------------------------------------
# Scripted provider (child side)
# ---------------------------------------------------------------------------

STREAM_PARAGRAPH = (
    "Here is a longer streamed answer with prose that wraps across the pane, "
    "some `inline code`, and a few sections so the markdown renderer does real work. "
)


def _make_provider_class() -> type:
    from ctx.ai.base import LLMStream
    from ctx.ai.providers.mock import MockProvider
    from ctx.protocol.types import StopReason, StreamDone, TextPart, ThinkPart, Usage

    class PerfProvider(MockProvider):
        def __init__(self, config: Any = None) -> None:
            super().__init__(config, scenario="simple_text")

        async def _stream_impl(self, messages: list[Any], **kwargs: Any) -> LLMStream:
            scenario = os.environ.get("PERF_SCENARIO", "stream")
            chars = int(os.environ.get("PERF_STREAM_CHARS", "8000"))
            chunk = int(os.environ.get("PERF_STREAM_CHUNK", "12"))
            delay_ms = float(os.environ.get("PERF_STREAM_DELAY_MS", "8"))
            request = int(os.environ.get("PERF_STREAM_REQUESTS", "1"))
            if scenario == "reply":
                body = ("Reply ok. " + "token " * chars).strip()
            elif scenario == "long":
                parts = []
                while sum(len(p) for p in parts) < chars:
                    parts.append(STREAM_PARAGRAPH)
                    if len(parts) % 4 == 0:
                        parts.append("\n\n```python\nfor i in range(3):\n    print(i)\n```\n\n")
                body = "".join(parts)
            else:
                body = STREAM_PARAGRAPH * (chars // len(STREAM_PARAGRAPH) + 1)
                body = body[:chars]
            body += "\n\nSTREAMDONE\n"

            async def iterator():
                if scenario == "thinking":
                    for piece in ("Let me think about that... ", "weighing options "):
                        yield ThinkPart(think=piece)
                        if delay_ms:
                            await asyncio.sleep(delay_ms / 1000)
                for index in range(0, len(body), max(1, chunk)):
                    yield TextPart(text=body[index : index + chunk])
                    if delay_ms:
                        await asyncio.sleep(delay_ms / 1000)
                yield StreamDone(stop_reason=StopReason.STOP)

            # PERF_STREAM_REQUESTS>1 only affects `reply` scenario: each
            # successive request (turn) returns the same short text.
            del request
            stream = LLMStream()
            stream.set_iterator(iterator())
            stream._id = "perf-1"
            stream._usage = Usage(input_tokens=10, output_tokens=len(body))
            return stream

    return PerfProvider


def _install_trace(path: str) -> None:
    """Instrument the app's hot methods and dump call stats on exit."""
    import atexit

    import ctx.code.app as appmod
    from ctx.term.canvas import Painter

    stats: dict[str, list[float]] = {
        "draw": [],
        "draw_forced": [],
        "on_stdin": [],
        "handle_event": [],
        "drain_events": [],
        "paint": [],
        "write": [],
    }
    writes = {"count": 0, "bytes": 0}

    def timed(cls: type, name: str, label: str | None = None) -> None:
        original = getattr(cls, name)

        def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
            t0 = time.perf_counter()
            try:
                return original(self, *args, **kwargs)
            finally:
                stats[label or name.lstrip("_")].append((time.perf_counter() - t0) * 1000)

        setattr(cls, name, wrapper)

    timed(appmod.VxApp, "_draw", "draw")
    timed(appmod.VxApp, "_on_stdin")
    timed(appmod.VxApp, "_handle_event")
    timed(appmod.VxApp, "_drain_events")
    timed(Painter, "paint", "paint")

    with contextlib.suppress(ImportError, AttributeError):
        from ctx.term.terminal import Terminal

        original_write = Terminal.write

        def write_wrapper(self: Any, data: str) -> Any:
            writes["count"] += 1
            writes["bytes"] += len(data)
            t0 = time.perf_counter()
            try:
                return original_write(self, data)
            finally:
                stats["write"].append((time.perf_counter() - t0) * 1000)

        Terminal.write = write_wrapper

    def dump() -> None:
        def summary(values: list[float]) -> dict[str, Any]:
            if not values:
                return {"n": 0}
            ordered = sorted(values)
            return {
                "n": len(ordered),
                "sum_ms": round(sum(ordered), 2),
                "median_ms": round(ordered[len(ordered) // 2], 3),
                "p95_ms": round(ordered[int(len(ordered) * 0.95)], 3),
                "max_ms": round(ordered[-1], 3),
            }

        payload = {key: summary(value) for key, value in stats.items()}
        payload["term_writes"] = writes
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, indent=2, sort_keys=True)

    atexit.register(dump)


def child_main() -> None:
    from ctx.ai.base import ProviderConfig

    provider_cls = _make_provider_class()

    import ctx.agent.runtime as runtime

    def create_provider(api_type: Any, config: ProviderConfig) -> Any:
        return provider_cls(config)

    runtime.create_provider = cast(Any, create_provider)
    # The headless/agent path may look the provider class up from here too.
    sys.argv = ["vx", "--model", "perf-model", "--no-agents"]

    trace_path = os.environ.get("PERF_TRACE")
    if trace_path:
        _install_trace(trace_path)
    if os.environ.get("PERF_DUMP"):
        import faulthandler

        faulthandler.dump_traceback_later(
            float(os.environ.get("PERF_DUMP_DELAY", "5")),
            file=open(os.environ["PERF_DUMP"], "w", encoding="utf-8"),  # noqa: SIM115
        )
    log_path = os.environ.get("PERF_LOG")
    if log_path:
        import logging

        handler = logging.FileHandler(log_path, mode="w", encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root = logging.getLogger()
        root.setLevel(logging.DEBUG)
        root.addHandler(handler)

    profile_path = os.environ.get("PERF_PROFILE")
    import ctx.code.cli as cli

    if profile_path:
        import cProfile

        prof = cProfile.Profile()
        prof.enable()
        try:
            cli.main()
        finally:
            prof.disable()
            prof.dump_stats(profile_path)
    else:
        cli.main()


# ---------------------------------------------------------------------------
# PTY driver (parent side)
# ---------------------------------------------------------------------------


class PtySession:
    def __init__(self, argv: list[str], *, cols: int = 120, rows: int = 40, env: dict[str, str]):
        self.cols = cols
        self.rows = rows
        self.chunks: list[tuple[float, bytes]] = []
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        pid = os.fork()
        if pid == 0:
            os.close(master)
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
            os.dup2(slave, 0)
            os.dup2(slave, 1)
            os.dup2(slave, 2)
            if slave > 2:
                os.close(slave)
            os.environ.update(env)
            os.execvp(argv[0], argv)
        os.close(slave)
        self.master = master
        self.pid = pid
        fl = fcntl.fcntl(master, fcntl.F_GETFL)
        fcntl.fcntl(master, fcntl.F_SETFL, fl | os.O_NONBLOCK)
        self.t0 = time.monotonic()
        self.closed = False
        self.all_data = bytearray()

    def pump(self, timeout: float = 0.0) -> list[tuple[float, bytes]]:
        """Read whatever is available, appending to ``chunks``."""
        ready, _, _ = select.select([self.master], [], [], max(0.0, timeout))
        got: list[tuple[float, bytes]] = []
        if not ready:
            return got
        while True:
            try:
                data = os.read(self.master, 65536)
            except BlockingIOError:
                break
            except OSError:
                self.closed = True
                break
            if not data:
                self.closed = True
                break
            now = time.monotonic()
            self.chunks.append((now, data))
            self.all_data.extend(data)
            got.append((now, data))
        return got

    def wait_for(self, needle: bytes, timeout: float = 20.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if needle in self.all_data:
                return True
            self.pump(0.02)
            self._reap()
            if self.closed:
                break
        return needle in self.all_data

    def send(self, data: bytes) -> float:
        now = time.monotonic()
        os.write(self.master, data)
        return now

    def _reap(self) -> None:
        try:
            done_pid, _ = os.waitpid(self.pid, os.WNOHANG)
            if done_pid:
                self.closed = True
        except ChildProcessError:
            self.closed = True

    def close(self) -> None:
        if not self.closed:
            with contextlib.suppress(Exception):
                os.killpg(os.getpgid(self.pid), signal.SIGTERM)
            with contextlib.suppress(OSError):
                os.close(self.master)


def _proc_stats(pid: int) -> dict[str, float] | None:
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            fields = fh.read().rsplit(")", 1)[1].split()
        utime = int(fields[11]) / os.sysconf("SC_CLK_TCK")
        stime = int(fields[12]) / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError):
        return None
    rss = None
    with (
        contextlib.suppress(OSError, ValueError),
        open(f"/proc/{pid}/status", encoding="utf-8") as fh,
    ):
        for line in fh:
            if line.startswith("VmRSS:"):
                rss = int(line.split()[1])
                break
    return {"cpu_s": utime + stime, "rss_kb": rss or 0.0}


def _ansi_visible_bytes(data: bytes) -> bool:
    """True when a chunk contains something beyond cursor positioning."""
    # Strip CSI sequences to see whether text changed.
    out = bytearray()
    i = 0
    while i < len(data):
        if data[i] == 0x1B and i + 1 < len(data) and data[i + 1] == ord("["):
            i += 2
            while i < len(data) and not (0x40 <= data[i] <= 0x7E):
                i += 1
            i += 1
            continue
        out.append(data[i])
        i += 1
    return any(32 <= b < 127 for b in out)


def run_pty_bench(args: argparse.Namespace) -> dict[str, Any]:
    env = dict(os.environ)
    env.update(
        {
            "TERM": "xterm-256color",
            "LANG": "C.UTF-8",
            "PERF_SCENARIO": args.scenario,
            "PERF_STREAM_CHARS": str(args.chars),
            "PERF_STREAM_CHUNK": str(args.chunk),
            "PERF_STREAM_DELAY_MS": str(args.delay_ms),
        }
    )
    # Avoid the ambiguous-width probe writing/reading terminal state: pin it.
    env.setdefault("VX_AMBIGUOUS_WIDTH", "1")
    if args.profile:
        env["PERF_PROFILE"] = args.profile
    if args.trace:
        env["PERF_TRACE"] = args.trace
    argv = [sys.executable, os.path.abspath(__file__), "--child"]
    sess = PtySession(argv, cols=args.cols, rows=args.rows, env=env)
    result: dict[str, Any] = {"cols": args.cols, "rows": args.rows, "scenario": args.scenario}
    try:
        ready = sess.wait_for(b"\xe2\x9d\xaf", timeout=25.0)
        result["startup_ready"] = ready
        result["startup_s"] = time.monotonic() - sess.t0
        booted = sess.wait_for(b"perf-model", timeout=25.0)
        result["runtime_ready"] = booted
        result["runtime_ready_s"] = time.monotonic() - sess.t0
        # Let boot settle so events/animations are not measured against boot.
        settle_deadline = time.monotonic() + args.settle
        while time.monotonic() < settle_deadline:
            sess.pump(0.05)
            sess._reap()

        # --- idle stage: no input for N seconds -------------------------
        idle_start = time.monotonic()
        idle_cpu0 = _proc_stats(sess.pid)
        chunks_before = len(sess.chunks)
        bytes_before = len(sess.all_data)
        while time.monotonic() < idle_start + args.idle:
            sess.pump(0.02)
            sess._reap()
        idle_cpu1 = _proc_stats(sess.pid)
        result["idle"] = {
            "seconds": args.idle,
            "chunks": len(sess.chunks) - chunks_before,
            "bytes": len(sess.all_data) - bytes_before,
            "cpu_s": (idle_cpu1["cpu_s"] - idle_cpu0["cpu_s"])
            if idle_cpu0 and idle_cpu1
            else None,
            "rss_kb": idle_cpu1["rss_kb"] if idle_cpu1 else None,
        }

        # --- typing stage -----------------------------------------------
        text = args.text
        latencies: list[float] = []
        for ch in text:
            base = len(sess.all_data)
            t_send = sess.send(ch.encode())
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                sess.pump(0.001)
                sess._reap()
                if len(sess.all_data) > base:
                    break
            latencies.append(time.monotonic() - t_send)
        # Send a burst at full speed and measure how long the echo takes to
        # settle on screen.
        burst = " the quick brown fox jumps over the lazy dog" * 2
        base = len(sess.all_data)
        burst_start = time.monotonic()
        sess.send(burst.encode())
        deadline = time.monotonic() + 5.0
        last_change = time.monotonic()
        last_len = len(sess.all_data)
        while time.monotonic() < deadline:
            sess.pump(0.005)
            sess._reap()
            if len(sess.all_data) != last_len:
                last_len = len(sess.all_data)
                last_change = time.monotonic()
            elif time.monotonic() - last_change > 0.12 and len(sess.all_data) > base:
                break
        burst_elapsed = last_change - burst_start
        latencies_sorted = sorted(latencies)
        result["typing"] = {
            "chars": len(text),
            "latency_ms_median": round(latencies_sorted[len(latencies_sorted) // 2] * 1000, 2),
            "latency_ms_p95": round(latencies_sorted[int(len(latencies_sorted) * 0.95)] * 1000, 2),
            "latency_ms_max": round(max(latencies) * 1000, 2),
            "burst_chars": len(burst),
            "burst_elapsed_ms": round(burst_elapsed * 1000, 2),
            "burst_chars_per_s": round(len(burst) / max(burst_elapsed, 1e-9), 1),
        }
        result["post_type_rss_kb"] = (_proc_stats(sess.pid) or {}).get("rss_kb")

        # Give the composer a moment to settle, then submit what was typed.
        settle_end = time.monotonic() + 0.15
        while time.monotonic() < settle_end:
            sess.pump(0.01)

        # --- streaming stage --------------------------------------------
        tail_before = len(sess.all_data)
        chunks_before = len(sess.chunks)
        cpu0 = _proc_stats(sess.pid)
        t_submit = time.monotonic()
        sess.send(b"\r")
        marker = b"STREAMDONE"
        deadline = t_submit + args.stream_timeout
        marker_at = None
        while time.monotonic() < deadline:
            sess.pump(0.005)
            sess._reap()
            if sess.closed:
                break
            if marker_at is None and marker in bytes(sess.all_data[tail_before:]):
                marker_at = time.monotonic()
                break
        if marker_at is None:
            marker_at = time.monotonic()
        # Let the post-stream repaint land.
        drain_until = time.monotonic() + 0.35
        while time.monotonic() < drain_until:
            sess.pump(0.01)
            sess._reap()
        stream_elapsed = marker_at - t_submit
        cpu1 = _proc_stats(sess.pid)
        stream_chunks = [c for c in sess.chunks[chunks_before:] if c[0] <= marker_at]
        stream_bytes = sum(len(d) for _, d in stream_chunks)
        visible_chunks = sum(1 for _, d in stream_chunks if _ansi_visible_bytes(d))
        gaps = []
        prev = t_submit
        for t, _ in stream_chunks:
            gaps.append(t - prev)
            prev = t
        gaps_sorted = sorted(gaps)
        result["stream"] = {
            "seconds": stream_elapsed,
            "chunks": len(stream_chunks),
            "visible_chunks": visible_chunks,
            "bytes": stream_bytes,
            "chunks_per_s": len(stream_chunks) / max(stream_elapsed, 1e-9),
            "gap_ms_median": gaps_sorted[len(gaps_sorted) // 2] * 1000 if gaps else None,
            "gap_ms_p95": gaps_sorted[int(len(gaps_sorted) * 0.95)] * 1000 if gaps else None,
            "gap_ms_max": gaps_sorted[-1] * 1000 if gaps else None,
            "cpu_s": (cpu1["cpu_s"] - cpu0["cpu_s"]) if cpu0 and cpu1 else None,
            "rss_kb": cpu1["rss_kb"] if cpu1 else None,
            "saw_marker": marker_at is not None and marker in bytes(sess.all_data),
        }
        if result["stream"]["cpu_s"] is not None:
            result["stream"]["cpu_fraction"] = result["stream"]["cpu_s"] / max(
                stream_elapsed, 1e-9
            )

        # --- exit ---------------------------------------------------------
        sess.send(b"\x03")
        time.sleep(0.15)
        sess.pump(0.05)
        sess.send(b"\x03")
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline and not sess.closed:
            sess.pump(0.05)
            sess._reap()
        result["exited_cleanly"] = sess.closed
        try:
            os.kill(sess.pid, 0)
            result["still_alive"] = True
        except ProcessLookupError:
            result["still_alive"] = False
        except PermissionError:
            result["still_alive"] = True
    finally:
        sess.close()
        # Reap after close
        with contextlib.suppress(Exception):
            os.kill(sess.pid, signal.SIGKILL)
        with contextlib.suppress(Exception):
            os.waitpid(sess.pid, 0)
    return result


# ---------------------------------------------------------------------------
# In-process benchmarks
# ---------------------------------------------------------------------------


class StubTerminal:
    _fd = -1

    def __init__(self, cols: int = 120, rows: int = 40) -> None:
        self.cols, self.rows = cols, rows
        self.written = 0

    def size(self) -> tuple[int, int]:
        return self.rows, self.cols

    def write(self, data: str) -> None:
        self.written += len(data)

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass


def run_inproc_bench(args: argparse.Namespace) -> dict[str, Any]:
    from ctx.code.app import VxApp
    from ctx.code.tui import blocks

    def make_app(n_blocks: int, *, sidebar: bool = False) -> VxApp:
        app = VxApp(cwd="/tmp", terminal=cast(Any, StubTerminal(args.cols, args.rows)))
        app._ready = asyncio.Event()
        app._ready.set()
        if sidebar:
            app._show_sidebar = True
        for i in range(n_blocks):
            if i % 3 == 0:
                app.viewport.add(blocks.UserTurn(text=f"user prompt {i} " + "word " * 20))
            elif i % 3 == 1:
                app.viewport.add(
                    blocks.Assistant(text=(f"answer {i} ") + "lorem ipsum dolor sit amet " * 15)
                )
            else:
                app.viewport.add(blocks.Notice(body=f"notice {i}"))
        return app

    out: dict[str, Any] = {"cols": args.cols, "rows": args.rows}

    def timed(fn, n: int) -> float:
        t0 = time.perf_counter()
        for _ in range(n):
            fn()
        return (time.perf_counter() - t0) / n * 1000

    idle: dict[str, float] = {}
    for n in (0, 50, 200, 1000):
        app = make_app(n)
        app._draw(force=True)
        idle[str(n)] = round(timed(app._draw, args.frames), 4)
    out["idle_draw_ms"] = idle

    side: dict[str, float] = {}
    for n in (0, 200, 1000):
        app = make_app(n, sidebar=True)
        app._draw(force=True)
        side[str(n)] = round(timed(app._draw, args.frames), 4)
    out["sidebar_draw_ms"] = side

    stream: dict[str, float] = {}
    for size in (2000, 10000, 40000):
        app = make_app(200)
        blk = blocks.Assistant(text=("x " * size), streaming=True)
        app.viewport.add(blk)
        app._draw(force=True)

        def step(blk=blk, app=app):
            blk.text += "tok "
            app.viewport.touch()
            app._draw()

        stream[str(size)] = round(timed(step, 20), 4)
    out["stream_draw_ms"] = stream

    app = make_app(100)
    app._draw(force=True)

    def type_char():
        app._handle_key("a")
        app._flush_draw()

    out["typing_with_draw_ms"] = round(timed(type_char, 100), 4)
    app2 = make_app(100)
    app2._draw(force=True)
    out["typing_no_draw_ms"] = round(timed(lambda: app2._handle_key("a"), 100), 4)

    # Long composer: type at the end of a 5000-char prompt.
    app3 = make_app(100)
    app3._input = "word " * 1000
    app3._cursor = len(app3._input)
    app3._draw(force=True)
    out["long_input_typing_ms"] = round(timed(lambda: app3._handle_key("a"), 50), 4)

    # Streaming event drain in-process: push TextDeltaEvents and drain.
    import ctx.code.app as app_module
    from ctx.core import TextDeltaEvent

    app_module.asyncio = asyncio

    app4 = make_app(200)
    app4._events = asyncio.Queue()
    app4._draw(force=True)
    payload = "token " * 50

    def drain_cycle():
        for _ in range(20):
            app4._events.put_nowait(TextDeltaEvent(delta=payload))
        app4._drain_events()
        app4._draw()

    out["drain_draw_ms"] = round(timed(drain_cycle, 20), 4)

    # Frame-diff bytes written per idle/streaming frame (what goes over the wire).
    app5 = make_app(200)
    app5._draw(force=True)
    term5 = cast(StubTerminal, app5.term)
    bytes_before = term5.written
    t0 = time.perf_counter()
    for _ in range(args.frames):
        app5._draw()
    elapsed = time.perf_counter() - t0
    out["idle_bytes_per_frame"] = (term5.written - bytes_before) / args.frames
    out["idle_loop_ms"] = round(elapsed / args.frames * 1000, 4)
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="vx TUI performance harness")
    parser.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--inproc", action="store_true", help="run in-process microbenchmarks")
    parser.add_argument("--profile", help="cProfile output path for the child process")
    parser.add_argument("--trace", help="hot-path timing JSON path for the child process")
    parser.add_argument("--json", help="write results as JSON here")
    parser.add_argument("--cols", type=int, default=120)
    parser.add_argument("--rows", type=int, default=40)
    parser.add_argument("--scenario", default="stream")
    parser.add_argument("--chars", type=int, default=8000)
    parser.add_argument("--chunk", type=int, default=12)
    parser.add_argument("--delay-ms", type=float, default=8.0)
    parser.add_argument("--text", default="hello perf")
    parser.add_argument("--idle", type=float, default=2.0)
    parser.add_argument("--settle", type=float, default=1.5)
    parser.add_argument("--stream-timeout", type=float, default=30.0)
    parser.add_argument("--frames", type=int, default=60)
    args = parser.parse_args()

    if args.child:
        child_main()
        return

    result = run_inproc_bench(args) if args.inproc else run_pty_bench(args)
    text = json.dumps(result, indent=2, sort_keys=True)
    print(text)
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
