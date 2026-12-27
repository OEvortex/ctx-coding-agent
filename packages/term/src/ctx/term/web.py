"""Serve a ctx.term TUI in a browser: a ``WebTerminal``, a stdlib server, one page.

The bridge is a drop-in for :class:`ctx.term.terminal.Terminal` plus a tiny
HTTP/WebSocket server. The app paints to the terminal as usual; the terminal
ships each write to xterm.js in the browser and feeds the browser's keystrokes
back through ``read_available()``. Nothing in the app changes beyond taking the
terminal it is given::

    from ctx.term import web

    def session(term):
        term.set_title("hello")
        term.write("hello from the browser\\r\\n")
        while not term.eof:
            data = term.read_available()
            if data:
                term.write(data.decode("utf-8", "replace"))
            time.sleep(0.02)

    web.serve(session, port=8000)

Stdlib only: the WebSocket handshake and framing are implemented here, and the
page pulls xterm.js from jsDelivr. Each browser connection runs its own
``session(term)`` so two tabs never share state.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import hashlib
import html
import json
import socket
import struct
import threading
import traceback
import urllib.parse
import webbrowser
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from ctx.term.utility import Escape

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

#: xterm.js and its addons ship in the package, so the page loads from the
#: local server with no CDN round-trip (and works offline).
_ASSET_DIR = Path(__file__).with_name("web_assets")
_ASSETS: dict[str, str] = {
    "xterm.js": "text/javascript; charset=utf-8",
    "xterm.css": "text/css; charset=utf-8",
    "addon-fit.js": "text/javascript; charset=utf-8",
    "addon-webgl.js": "text/javascript; charset=utf-8",
    "addon-canvas.js": "text/javascript; charset=utf-8",
}
_ASSET_CACHE: dict[str, tuple[bytes, bytes]] = {}
_ASSET_LOCK = threading.Lock()

_OP_CONT = 0x0
_OP_TEXT = 0x1
_OP_BINARY = 0x2
_OP_CLOSE = 0x8
_OP_PING = 0x9
_OP_PONG = 0xA

_CLOSE_MESSAGE = (
    f"\r\n{Escape.FG_256.format(245)}[connection closed - reload to reconnect]{Escape.RESET}\r\n"
)

#: The page: xterm.js fills the viewport, one WebSocket carries screen bytes
#: out and JSON keystrokes/resizes in. Placeholders are substituted server-side.
_PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<link rel="stylesheet" href="/assets/xterm.css">
<style>
  html, body { margin: 0; height: 100%; background: #0b0e14; overflow: hidden; }
  #screen { position: absolute; inset: 0; padding: 6px; box-sizing: border-box; }
</style>
</head>
<body>
<div id="screen"></div>
<script src="/assets/xterm.js"></script>
<script src="/assets/addon-fit.js"></script>
<script src="/assets/addon-webgl.js"></script>
<script src="/assets/addon-canvas.js"></script>
<script>
(() => {
  const term = new Terminal({
    cursorBlink: true,
    scrollback: 5000,
    fontSize: 14,
    fontFamily: 'ui-monospace, "JetBrains Mono", "DejaVu Sans Mono", Menlo, Consolas, monospace',
    theme: { background: '#0b0e14', foreground: '#d5dae2', cursor: '#d5dae2' },
  });
  const fit = new FitAddon.FitAddon();
  term.loadAddon(fit);
  term.open(document.getElementById('screen'));
  // The DOM renderer is fine for a line of text and far too slow for a
  // full-screen TUI repainting at 60fps; prefer WebGL, then 2D canvas.
  try {
    const webgl = new WebglAddon.WebglAddon();
    webgl.onContextLoss(() => webgl.dispose());
    term.loadAddon(webgl);
  } catch (err) {
    try { term.loadAddon(new CanvasAddon.CanvasAddon()); } catch (err2) {}
  }
  fit.fit();

  let socket = null;
  let queue = [];

  function send(msg) {
    const text = JSON.stringify(msg);
    if (socket && socket.readyState === WebSocket.OPEN) socket.send(text);
    else queue.push(text);
  }

  term.onData((data) => send({ type: 'input', data }));
  term.onResize(({ cols, rows }) => send({ type: 'resize', cols, rows }));
  term.onTitleChange((title) => { if (title) document.title = title; });
  window.addEventListener('resize', () => fit.fit());
  if (window.ResizeObserver) {
    new ResizeObserver(() => fit.fit()).observe(document.getElementById('screen'));
  }
  // A tap/click has to focus xterm's hidden textarea before mobile keyboards open.
  document.getElementById('screen').addEventListener('click', () => term.focus());

  const scheme = location.protocol === 'https:' ? 'wss' : 'ws';
  socket = new WebSocket(scheme + '://' + location.host + '/ws');
  socket.onopen = () => {
    fit.fit();
    send({ type: 'resize', cols: term.cols, rows: term.rows });
    for (const msg of queue) socket.send(msg);
    queue = [];
  };
  socket.onmessage = (event) => term.write(event.data);
  socket.onclose = () => {
    term.write(__CLOSE_MESSAGE__);
  };
  term.focus();
})();
</script>
</body>
</html>
"""


def _accept_key(key: str) -> str:
    """The ``Sec-WebSocket-Accept`` header for a client's ``Sec-WebSocket-Key``."""
    digest = hashlib.sha1((key + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def _asset(name: str) -> tuple[bytes, bytes]:
    """``(raw, gzip)`` bytes for one bundled asset, read and compressed once."""
    with _ASSET_LOCK:
        cached = _ASSET_CACHE.get(name)
        if cached is None:
            raw = (_ASSET_DIR / name).read_bytes()
            cached = (raw, gzip.compress(raw, compresslevel=6))
            _ASSET_CACHE[name] = cached
        return cached


def _frame(opcode: int, payload: bytes) -> bytes:
    """One unmasked server-to-client frame (server frames are never masked)."""
    head = bytearray([0x80 | opcode])
    size = len(payload)
    if size < 126:
        head.append(size)
    elif size < 65536:
        head.append(126)
        head.extend(struct.pack("!H", size))
    else:
        head.append(127)
        head.extend(struct.pack("!Q", size))
    return bytes(head) + payload


class _Channel:
    """Minimal RFC 6455 connection: reads complete client messages, sends frames."""

    def __init__(self, sock: Any) -> None:
        self._sock = sock
        self._buf = bytearray()
        self._send_lock = threading.Lock()
        self.closed = False

    def _read_exact(self, count: int) -> bytes | None:
        while len(self._buf) < count:
            try:
                chunk = self._sock.recv(max(4096, count - len(self._buf)))
            except OSError:
                return None
            if not chunk:
                return None
            self._buf.extend(chunk)
        out = bytes(self._buf[:count])
        del self._buf[:count]
        return out

    def _read_frame(self) -> tuple[bool, int, bytes] | None:
        head = self._read_exact(2)
        if head is None:
            return None
        fin = bool(head[0] & 0x80)
        opcode = head[0] & 0x0F
        masked = bool(head[1] & 0x80)
        size = head[1] & 0x7F
        if size == 126:
            raw = self._read_exact(2)
            if raw is None:
                return None
            size = struct.unpack("!H", raw)[0]
        elif size == 127:
            raw = self._read_exact(8)
            if raw is None:
                return None
            size = struct.unpack("!Q", raw)[0]
        mask = self._read_exact(4) if masked else b""
        if masked and mask is None:
            return None
        payload = self._read_exact(size) if size else b""
        if payload is None:
            return None
        if masked and mask:
            payload = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
        return fin, opcode, payload

    def read_message(self) -> tuple[int, bytes] | None:
        """The next complete ``(opcode, payload)``, reassembling continuations."""
        frame = self._read_frame()
        if frame is None:
            return None
        fin, opcode, payload = frame
        if fin or opcode >= 8:
            return opcode, payload
        parts = [payload]
        while True:
            nxt = self._read_frame()
            if nxt is None:
                return None
            nxt_fin, nxt_opcode, nxt_payload = nxt
            if nxt_opcode >= 8:
                return nxt_opcode, nxt_payload
            parts.append(nxt_payload)
            if nxt_fin:
                return opcode, b"".join(parts)

    def send(self, opcode: int, payload: bytes) -> None:
        with self._send_lock:
            if self.closed:
                return
            try:
                self._sock.sendall(_frame(opcode, payload))
            except OSError:
                self.closed = True

    def send_text(self, text: str) -> None:
        self.send(_OP_TEXT, text.encode("utf-8", "replace"))


class WebTerminal:
    """A :class:`ctx.term.terminal.Terminal` stand-in whose screen is a browser.

    It implements the surface a ctx.term app uses: :meth:`enter`/:meth:`exit`,
    :meth:`write`, :meth:`read_available`, :meth:`size`, :meth:`eof`,
    :meth:`set_title`, plus the context-manager protocol. ``write`` hands the
    ANSI string to the browser; browser keystrokes land in the buffer that
    ``read_available`` drains.
    """

    def __init__(
        self, cols: int = 100, rows: int = 30, send: Callable[[str], None] | None = None
    ) -> None:
        self._cols = max(20, cols)
        self._rows = max(5, rows)
        self._send = send
        self._input = bytearray()
        self._lock = threading.Lock()
        self._eof = False
        self.alternate_screen = True
        self.mouse = True
        self.early_input = b""
        self.keyboard_protocol_active = False
        self.title = ""

    def attach(self, send: Callable[[str], None]) -> None:
        self._send = send

    def feed(self, data: bytes) -> None:
        with self._lock:
            self._input.extend(data)

    def close(self) -> None:
        """The browser went away; the app sees ``eof`` and exits its loop."""
        self._eof = True

    def resize(self, cols: int, rows: int) -> None:
        self._cols = max(20, cols)
        self._rows = max(5, rows)

    # -- Terminal API ------------------------------------------------------

    @property
    def eof(self) -> bool:
        return self._eof

    def enter(self) -> None:
        if self.alternate_screen:
            self.write(Escape.ALT_SCREEN_ON + Escape.CURSOR_HIDE)
        self.write(Escape.PASTE_ON)
        if self.mouse:
            self.write(Escape.MOUSE_ON)

    def exit(self) -> None:
        if self.mouse:
            self.write(Escape.MOUSE_OFF)
        self.write(Escape.PASTE_OFF)
        if self.alternate_screen:
            self.write(Escape.CURSOR_SHOW + Escape.ALT_SCREEN_OFF)

    def __enter__(self) -> WebTerminal:
        self.enter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.exit()

    def write(self, data: str) -> None:
        if self._send is not None:
            self._send(data)

    def read_available(self, max_bytes: int = 65536) -> bytes:
        with self._lock:
            if not self._input:
                return b""
            data = bytes(self._input[:max_bytes])
            del self._input[:max_bytes]
            return data

    def size(self) -> tuple[int, int]:
        from ctx.term.terminal import TerminalSize

        return TerminalSize(self._rows, self._cols)

    def set_title(self, text: str) -> None:
        from ctx.term.terminal import _single_line

        title = _single_line(text)
        self.title = title
        if title:
            self.write(Escape.TITLE_SET.format(title))

    def notify(self, text: str, *, title: str = "ctx") -> None:
        from ctx.term.terminal import _single_line

        body = _single_line(text)
        if body:
            self.write(Escape.NOTIFY_OSC777.format(_single_line(title, limit=64), body))

    def set_progress(self, fraction: float | None) -> None:
        pass

    def bell(self) -> None:
        self.write("\x07")

    def probe_ambiguous(self, *, timeout: float = 0.15) -> tuple[int | None, bytes]:
        """No cell-width probe in a browser: xterm.js draws ambiguous glyphs single."""
        return None, b""

    def set_pointer(self, shape: str) -> bool:
        """Pointer shapes are terminal-specific; xterm.js keeps its own cursor."""
        return False

    def clear_pointer(self) -> None:
        pass

    def write_scrollback(self, rows: Any, *, cols: int | None = None) -> bool:
        return False


class _HTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    session: Callable[[WebTerminal], Any]
    cols: int
    rows: int
    page: str


class _Handler(BaseHTTPRequestHandler):
    server: Any
    #: Keep-alive: the page pulls five assets over one warm connection.
    protocol_version = "HTTP/1.1"
    #: The app writes many small frames; Nagle would hold each one for an ACK.
    disable_nagle_algorithm = True

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        path = urllib.parse.urlsplit(self.path).path
        if path == "/ws":
            self._websocket()
            return
        if path in ("/", "/index.html"):
            body = self.server.page.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if path.startswith("/assets/"):
            name = path[len("/assets/") :]
            content_type = _ASSETS.get(name)
            if content_type is not None:
                self._send_asset(name, content_type)
                return
        self.send_error(404)

    def _send_asset(self, name: str, content_type: str) -> None:
        raw, packed = _asset(name)
        use_gzip = "gzip" in self.headers.get("Accept-Encoding", "")
        body = packed if use_gzip else raw
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        if use_gzip:
            self.send_header("Content-Encoding", "gzip")
        self.end_headers()
        self.wfile.write(body)

    def _websocket(self) -> None:
        key = self.headers.get("Sec-WebSocket-Key")
        if not key or self.headers.get("Upgrade", "").lower() != "websocket":
            self.send_error(400, "expected a WebSocket upgrade")
            return
        self.wfile.write(
            (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {_accept_key(key)}\r\n\r\n"
            ).encode("ascii")
        )
        self.wfile.flush()
        self.close_connection = True
        channel = _Channel(self.connection)
        terminal = WebTerminal(self.server.cols, self.server.rows, channel.send_text)
        worker = threading.Thread(
            target=_run_session,
            args=(self.server.session, terminal),
            name="ctx-term-session",
            daemon=True,
        )
        worker.start()
        try:
            while True:
                message = channel.read_message()
                if message is None:
                    break
                opcode, payload = message
                if opcode == _OP_CLOSE:
                    channel.send(_OP_CLOSE, payload[:2])
                    break
                if opcode == _OP_PING:
                    channel.send(_OP_PONG, payload)
                elif opcode in (_OP_TEXT, _OP_BINARY):
                    _handle_message(terminal, payload)
        finally:
            channel.closed = True
            terminal.close()
            worker.join(timeout=2.0)
            with contextlib.suppress(OSError):
                self.connection.shutdown(socket.SHUT_RDWR)


def _handle_message(terminal: WebTerminal, payload: bytes) -> None:
    try:
        message = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        terminal.feed(payload)
        return
    if not isinstance(message, dict):
        return
    kind = message.get("type")
    if kind == "input":
        data = message.get("data")
        if isinstance(data, str):
            terminal.feed(data.encode("utf-8", "replace"))
    elif kind == "resize":
        cols, rows = message.get("cols"), message.get("rows")
        if isinstance(cols, int) and isinstance(rows, int):
            terminal.resize(cols, rows)


def _run_session(session: Callable[[WebTerminal], Any], terminal: WebTerminal) -> None:
    try:
        terminal.enter()
        session(terminal)
    except Exception:  # noqa: BLE001 - a session crash must not take the server down
        traceback.print_exc()
        terminal.write(
            f"\r\n{Escape.SGR.format('31')}the app crashed; see the server log{Escape.RESET}\r\n"
        )
    finally:
        terminal.exit()


class WebServer:
    """An HTTP server with one page and a WebSocket, one app session per client."""

    def __init__(
        self,
        session: Callable[[WebTerminal], Any],
        *,
        host: str = "127.0.0.1",
        port: int = 8000,
        cols: int = 100,
        rows: int = 30,
        title: str = "ctx-term",
    ) -> None:
        self.session = session
        self.host = host
        self.port = port
        self.cols = max(20, cols)
        self.rows = max(5, rows)
        self.title = title
        self._httpd: _HTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stopped = threading.Event()

    @property
    def url(self) -> str:
        host = self.host
        if host in ("0.0.0.0", ""):
            host = "127.0.0.1"
        elif ":" in host and not host.startswith("["):
            host = f"[{host}]"
        return f"http://{host}:{self.port}/"

    def start(self) -> WebServer:
        if self._httpd is not None:
            return self
        page = _PAGE.replace("__TITLE__", html.escape(self.title)).replace(
            "__CLOSE_MESSAGE__", json.dumps(_CLOSE_MESSAGE)
        )
        for name in _ASSETS:
            with contextlib.suppress(OSError):
                _asset(name)
        httpd = _HTTPServer((self.host, self.port), _Handler)
        httpd.session = self.session
        httpd.cols = self.cols
        httpd.rows = self.rows
        httpd.page = page
        self._httpd = httpd
        self.port = int(httpd.server_address[1])
        self._thread = threading.Thread(
            target=httpd.serve_forever,
            kwargs={"poll_interval": 0.1},
            name="ctx-term-web",
            daemon=True,
        )
        self._thread.start()
        return self

    def wait(self, timeout: float | None = None) -> None:
        self._stopped.wait(timeout)

    def stop(self) -> None:
        httpd = self._httpd
        if httpd is None:
            return
        self._httpd = None
        httpd.shutdown()
        httpd.server_close()
        self._stopped.set()


def serve(
    session: Callable[[WebTerminal], Any],
    *,
    host: str = "127.0.0.1",
    port: int = 8000,
    cols: int = 100,
    rows: int = 30,
    title: str = "ctx-term",
    open_browser: bool = False,
) -> None:
    """Serve ``session`` in a browser and block until interrupted."""
    server = WebServer(session, host=host, port=port, cols=cols, rows=rows, title=title)
    server.start()
    print(f"ctx.term.web: {title} at {server.url} (ctrl+c to stop)", flush=True)
    if open_browser:
        webbrowser.open(server.url)
    try:
        server.wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
