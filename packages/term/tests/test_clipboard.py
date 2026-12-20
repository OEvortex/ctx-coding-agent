"""Contract tests for `ctx.term.clipboard`: tool selection, failure, no injection.

Every subprocess is faked, so nothing here touches a real clipboard or a real
tool binary.
"""

from __future__ import annotations

import base64
import subprocess
import types

import pytest
from ctx.term import clipboard

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


class FakeRun:
    """Stand-in for ``subprocess.run``: records calls, returns canned stdout."""

    def __init__(self, handler=None):
        self.calls: list[tuple[list[str], dict]] = []
        self._handler = handler or (lambda command, kwargs: b"")

    def __call__(self, command, **kwargs):
        self.calls.append((list(command), dict(kwargs)))
        return types.SimpleNamespace(stdout=self._handler(list(command), kwargs))


def _which_all(monkeypatch):
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: f"/usr/bin/{name}")


def _which_none(monkeypatch):
    monkeypatch.setattr(clipboard.shutil, "which", lambda name: None)


def _off_wayland(monkeypatch):
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.delenv("TERMUX_VERSION", raising=False)


def _install_run(monkeypatch, handler=None):
    fake = FakeRun(handler)
    monkeypatch.setattr(clipboard.subprocess, "run", fake)
    return fake


def _linux(monkeypatch):
    monkeypatch.setattr(clipboard.sys, "platform", "linux")


class TestCopyTextDispatch:
    def test_osc52_sequence_is_always_emitted(self, monkeypatch, capsys):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        _which_none(monkeypatch)
        clipboard.copy_text("hi")
        payload = base64.b64encode(b"hi").decode()
        assert capsys.readouterr().out == f"\033]52;c;{payload}\a"

    def test_darwin_uses_pbcopy(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "darwin")
        _which_all(monkeypatch)
        fake = _install_run(monkeypatch)
        clipboard.copy_text("hello")
        assert fake.calls[0][0] == ["pbcopy"]
        _command, kwargs = fake.calls[0]
        assert kwargs["input"] == "hello"
        assert kwargs["text"] is True
        assert kwargs["check"] is True
        assert kwargs["timeout"] == 5

    def test_windows_uses_clip(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "win32")
        _which_all(monkeypatch)
        fake = _install_run(monkeypatch)
        clipboard.copy_text("hello")
        assert fake.calls[0][0] == ["clip"]

    def test_termux_uses_termux_clipboard_set(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        monkeypatch.setenv("TERMUX_VERSION", "0.118")
        _which_all(monkeypatch)
        fake = _install_run(monkeypatch)
        clipboard.copy_text("hello")
        assert fake.calls[0][0] == ["termux-clipboard-set"]

    def test_wayland_prefers_wl_copy(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        _which_all(monkeypatch)
        fake = _install_run(monkeypatch)
        clipboard.copy_text("hello")
        tools = [command[0] for command, _ in fake.calls]
        assert tools == ["wl-copy"]

    def test_wayland_falls_back_to_xclip_when_wl_copy_missing(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        monkeypatch.setattr(
            clipboard.shutil,
            "which",
            lambda name: None if name == "wl-copy" else f"/usr/bin/{name}",
        )
        fake = _install_run(monkeypatch)
        clipboard.copy_text("hello")
        tools = [command[0] for command, _ in fake.calls]
        assert tools == ["xclip"]
        assert "xsel" not in tools

    def test_plain_x11_tries_xclip_then_xsel(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        # xclip is missing, xsel is present: only xsel runs.
        monkeypatch.setattr(
            clipboard.shutil, "which", lambda name: None if name == "xclip" else f"/usr/bin/{name}"
        )
        fake = _install_run(monkeypatch)
        clipboard.copy_text("hello")
        tools = [command[0] for command, _ in fake.calls]
        assert tools == ["xsel"]

    def test_missing_binary_returns_without_error(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        _which_none(monkeypatch)
        fake = _install_run(monkeypatch)
        assert clipboard.copy_text("hello") is None
        assert fake.calls == []


class TestNoInjection:
    def test_text_goes_through_stdin_not_the_command_line(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "darwin")
        _which_all(monkeypatch)
        fake = _install_run(monkeypatch)
        hostile = "x; rm -rf / $(id) `whoami`\nsecond line"
        clipboard.copy_text(hostile)
        command, kwargs = fake.calls[0]
        assert command == ["pbcopy"]
        assert kwargs["input"] == hostile
        assert kwargs.get("shell", False) is False

    def test_osc52_payload_is_base64_not_raw(self, monkeypatch, capsys):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        _which_none(monkeypatch)
        clipboard.copy_text("\033]0;evil\a")
        out = capsys.readouterr().out
        assert "\033]0;evil" not in out
        assert base64.b64encode(b"\033]0;evil\a").decode() in out


class TestRunTool:
    def test_missing_binary_is_false(self, monkeypatch):
        _which_none(monkeypatch)
        assert clipboard._run_tool(["nope"], "x") is False

    def test_subprocess_failure_is_false_not_raised(self, monkeypatch):
        _which_all(monkeypatch)
        _install_run(monkeypatch, lambda command, kwargs: (_ for _ in ()).throw(OSError("boom")))
        assert clipboard._run_tool(["pbcopy"], "x") is False

    def test_checked_failure_is_false_not_raised(self, monkeypatch):
        _which_all(monkeypatch)

        def boom(command, kwargs):
            raise subprocess.CalledProcessError(1, command)

        _install_run(monkeypatch, boom)
        assert clipboard._run_tool(["pbcopy"], "x") is False


class TestReadImage:
    def test_darwin_delegates_to_mac_helper(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "darwin")
        sentinel = (b"png", "image/png")
        monkeypatch.setattr(clipboard, "_mac_image", lambda: sentinel)
        assert clipboard.read_image() is sentinel

    def test_wayland_pastes_png(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        _which_all(monkeypatch)
        _install_run(monkeypatch, lambda command, kwargs: PNG)
        assert clipboard.read_image() == (PNG, "image/png")

    def test_x11_reads_an_offered_image_target(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        _which_all(monkeypatch)

        def handler(command, kwargs):
            if "TARGETS" in command:
                return b"text/plain\nimage/png\n"
            return PNG

        _install_run(monkeypatch, handler)
        assert clipboard.read_image() == (PNG, "image/png")

    def test_no_image_target_returns_none(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        _which_all(monkeypatch)
        _install_run(monkeypatch, lambda command, kwargs: b"text/plain\n")
        assert clipboard.read_image() is None

    def test_no_tool_returns_none(self, monkeypatch):
        _linux(monkeypatch)
        _off_wayland(monkeypatch)
        _which_none(monkeypatch)
        assert clipboard.read_image() is None

    def test_windows_decodes_base64_png(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "win32")
        encoded = base64.b64encode(PNG).decode()
        _install_run(monkeypatch, lambda command, kwargs: encoded)
        assert clipboard.read_image() == (PNG, "image/png")

    def test_windows_bad_base64_returns_none(self, monkeypatch):
        monkeypatch.setattr(clipboard.sys, "platform", "win32")
        _install_run(monkeypatch, lambda command, kwargs: "not base64!!!")
        assert clipboard.read_image() is None


class TestSniffMime:
    @pytest.mark.parametrize(
        ("data", "mime"),
        [
            (PNG, "image/png"),
            (b"\xff\xd8\xff\xe0", "image/jpeg"),
            (b"GIF87a....", "image/gif"),
            (b"GIF89a....", "image/gif"),
            (b"RIFF\x00\x00\x00\x00WEBP", "image/webp"),
            (b"BM\x00\x00", "image/bmp"),
            (b"not an image", None),
            (b"", None),
        ],
    )
    def test_detects_by_magic_bytes(self, data, mime):
        assert clipboard._sniff_mime(data) == mime


class TestOnWayland:
    def test_wayland_display_env(self, monkeypatch):
        _off_wayland(monkeypatch)
        monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
        assert clipboard._on_wayland() is True

    def test_xdg_session_type(self, monkeypatch):
        _off_wayland(monkeypatch)
        monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
        assert clipboard._on_wayland() is True

    def test_neither_is_false(self, monkeypatch):
        _off_wayland(monkeypatch)
        assert clipboard._on_wayland() is False


class TestCaptureTool:
    def test_missing_binary_returns_none(self, monkeypatch):
        _which_none(monkeypatch)
        assert clipboard._capture_tool(["nope"]) is None

    def test_failure_returns_none(self, monkeypatch):
        _which_all(monkeypatch)
        _install_run(monkeypatch, lambda command, kwargs: (_ for _ in ()).throw(OSError()))
        assert clipboard._capture_tool(["xclip"]) is None
