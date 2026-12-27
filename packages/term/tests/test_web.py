"""ctx.term.web: the browser bridge, exercised over a real loopback socket."""

from __future__ import annotations

import base64
import gzip
import json
import os
import socket
import struct
import time
import urllib.request

from ctx.term import web


def test_accept_key_matches_the_rfc6455_vector():
    assert web._accept_key("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_frame_lengths_use_the_three_encodings():
    small = web._frame(web._OP_TEXT, b"hi")
    assert small == b"\x81\x02hi"
    medium = web._frame(web._OP_TEXT, b"x" * 200)
    assert medium[:4] == b"\x81\x7e\x00\xc8"
    large = web._frame(web._OP_TEXT, b"x" * 70000)
    assert large[:2] == b"\x81\x7f"
    assert struct.unpack("!Q", large[2:10])[0] == 70000


def test_webterminal_mirrors_the_terminal_surface():
    sent: list[str] = []
    term = web.WebTerminal(80, 24, sent.append)
    assert term.size() == (24, 80)
    term.write("hi")
    assert sent == ["hi"]
    term.feed(b"abc")
    assert term.read_available() == b"abc"
    assert term.read_available() == b""
    term.resize(120, 40)
    assert term.size() == (40, 120)
    term.resize(1, 1)
    assert term.size() == (5, 20)
    assert not term.eof
    term.close()
    assert term.eof
    fresh = web.WebTerminal()
    fresh.attach(sent.append)
    sent.clear()
    with fresh:
        pass
    assert sent[0] == "\x1b[?1049h\x1b[?25l"
    assert sent[-1] == "\x1b[?25h\x1b[?1049l"


def test_control_messages_drive_the_terminal():
    terminal = web.WebTerminal()
    web._handle_message(terminal, json.dumps({"type": "input", "data": "ü"}).encode())
    assert terminal.read_available() == "ü".encode()
    web._handle_message(terminal, json.dumps({"type": "resize", "cols": 90, "rows": 20}).encode())
    assert terminal.size() == (20, 90)
    web._handle_message(terminal, b"raw")
    assert terminal.read_available() == b"raw"


def _masked(payload: bytes, opcode: int = web._OP_TEXT) -> bytes:
    mask = os.urandom(4)
    size = len(payload)
    head = bytearray([0x80 | opcode])
    if size < 126:
        head.append(0x80 | size)
    elif size < 65536:
        head.append(0x80 | 126)
        head.extend(struct.pack("!H", size))
    else:
        head.append(0x80 | 127)
        head.extend(struct.pack("!Q", size))
    masked = bytes(byte ^ mask[index % 4] for index, byte in enumerate(payload))
    return bytes(head) + mask + masked


def _recv_exact(sock: socket.socket, count: int) -> bytes:
    buf = b""
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise AssertionError("socket closed")
        buf += chunk
    return buf


def _read_frame(sock: socket.socket) -> tuple[int, bytes]:
    head = _recv_exact(sock, 2)
    opcode = head[0] & 0x0F
    assert not head[1] & 0x80, "server frames must not be masked"
    size = head[1] & 0x7F
    if size == 126:
        size = struct.unpack("!H", _recv_exact(sock, 2))[0]
    elif size == 127:
        size = struct.unpack("!Q", _recv_exact(sock, 8))[0]
    return opcode, _recv_exact(sock, size)


def _open(port: int) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port), timeout=5)
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    sock.sendall(
        (
            "GET /ws HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        ).encode("ascii")
    )
    head = b""
    while b"\r\n\r\n" not in head:
        head += sock.recv(4096)
    assert head.startswith(b"HTTP/1.1 101")
    assert web._accept_key(key).encode("ascii") in head
    return sock


def _collect(sock: socket.socket, needle: str, limit: float = 5.0) -> str:
    deadline = time.monotonic() + limit
    text = ""
    while needle not in text and time.monotonic() < deadline:
        _, payload = _read_frame(sock)
        text += payload.decode("utf-8", "replace")
    return text


def _echo_session(term: web.WebTerminal) -> None:
    term.write("ready\r\n")
    while not term.eof:
        data = term.read_available()
        if data:
            term.write("echo:" + data.decode("utf-8", "replace") + "\r\n")
        time.sleep(0.01)


def test_bundled_assets_are_served_locally_with_cache_and_gzip():
    server = web.WebServer(_echo_session, port=0).start()
    try:
        request = urllib.request.Request(
            server.url + "assets/xterm.js", headers={"Accept-Encoding": "gzip"}
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            body = response.read()
            assert response.status == 200
            assert response.headers.get("Content-Encoding") == "gzip"
            assert "immutable" in response.headers.get("Cache-Control", "")
        assert len(gzip.decompress(body)) > 10000
    finally:
        server.stop()


def test_serves_the_page_and_runs_a_session_per_websocket():
    server = web.WebServer(_echo_session, port=0).start()
    try:
        with urllib.request.urlopen(server.url, timeout=5) as response:
            page = response.read().decode("utf-8")
        assert response.status == 200
        assert "xterm" in page
        assert "WebSocket" in page

        first = _open(server.port)
        second = _open(server.port)
        try:
            assert "ready" in _collect(first, "ready")
            assert "ready" in _collect(second, "ready")
            second.sendall(_masked(json.dumps({"type": "input", "data": "one"}).encode()))
            assert "echo:one" in _collect(second, "echo:one")
            first.sendall(_masked(json.dumps({"type": "input", "data": "two"}).encode()))
            first_text = _collect(first, "echo:two")
            assert "echo:two" in first_text
            assert "echo:one" not in first_text
        finally:
            first.close()
            second.close()
    finally:
        server.stop()


def test_webterminal_has_terminal_probe_and_sanitizes_title():
    term = web.WebTerminal()
    assert term.probe_ambiguous() == (None, b"")
    sent: list[str] = []
    term.attach(sent.append)
    term.set_title("hi\x07\x1b]0;evil")
    assert sent == ["\x1b]0;hi]0;evil\x07"]


def test_url_is_clickable_when_bound_to_all_interfaces():
    server = web.WebServer(_echo_session, host="0.0.0.0", port=1234)
    assert server.url == "http://127.0.0.1:1234/"


def test_webterminal_enables_mouse_and_paste_modes():
    from ctx.term import terminal

    sent: list[str] = []
    term = web.WebTerminal(80, 24, sent.append)
    with term:
        pass
    joined = "".join(sent)
    assert terminal._MOUSE_ON in joined
    assert terminal._MOUSE_OFF in joined
    assert terminal._PASTE_ON in joined
    assert terminal._PASTE_OFF in joined
    assert term.set_pointer("pointer") is False
    term.clear_pointer()
