import base64
import binascii
import contextlib
import os
import shutil
import subprocess
import sys
import tempfile

from ctx.term.utility import Escape


def read_text() -> str | None:
    """The clipboard's text, or ``None`` when it holds none.

    Tries the platform's paste tools in order and returns the first text one
    of them hands back; no tool installed, a tool that fails, or a clipboard
    holding an image instead of text gives ``None``. Never raises -- a host
    pasting into a composer wants silence, not a traceback.

    The Linux paste tools terminate their output with a newline the
    clipboard does not hold, so exactly one trailing ``\n`` is dropped -- and
    macOS's ``pbpaste`` is treated the same way for one rule instead of two,
    which costs a clip that genuinely ends in a blank line.
    """
    for command in paste_commands():
        raw = capture_tool(command)
        if not raw:
            continue
        encoded = raw.decode("utf-8", errors="replace")
        if encoded.endswith("\r\n"):
            # PowerShell writes CRLF on Windows; the clipboard holds neither.
            encoded = encoded[:-2]
        elif encoded.endswith("\n"):
            encoded = encoded[:-1]
        return encoded
    return None


def paste_commands() -> tuple[list[str], ...]:
    """The paste commands tried on this platform, in preference order.

    Public so a host can run the same selection for its own target (an image
    flavour, say) instead of hard-coding a second list that drifts.
    """
    if sys.platform == "darwin":
        return (["pbpaste"],)
    if sys.platform == "win32":
        # Windows PowerShell redirects in the console code page; ask for UTF-8
        # so non-ASCII text is not decoded as mojibake.
        return (
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; Get-Clipboard -Raw",
            ],
        )
    commands: list[list[str]] = []
    if os.environ.get("TERMUX_VERSION"):
        commands.append(["termux-clipboard-get"])
    if _on_wayland():
        # ``--no-newline`` is wl-paste's own answer to the trailing newline
        # the other tools append; the return of read_text() drops what is left.
        commands.append(["wl-paste", "--no-newline"])
    commands.append(["xclip", "-selection", "clipboard", "-o"])
    commands.append(["xsel", "--clipboard", "--output"])
    return tuple(commands)


def read_image() -> tuple[bytes, str] | None:
    """Read image data from the system clipboard.

    Returns (raw_bytes, mime_type), or None when the clipboard holds no
    image (or no platform tool is available). Raw bytes may be any of the
    formats sniffed by _sniff_mime.
    """
    if sys.platform == "darwin":
        return _mac_image()

    if sys.platform == "win32":
        return _win_image()

    if _on_wayland():
        image = _capture_image(["wl-paste", "--type", "image/png"])
        if image:
            return image

    targets = capture_tool(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"])
    if targets is not None:
        for line in targets.decode(errors="replace").splitlines():
            target = line.strip()
            if not target.startswith("image/"):
                continue
            image = _capture_image(["xclip", "-selection", "clipboard", "-t", target, "-o"])
            if image:
                return image

    return None


def copy_text(text: str) -> None:
    encoded = base64.b64encode(text.encode("utf-8", errors="replace")).decode()
    if sys.stdout is not None:
        with contextlib.suppress(OSError, ValueError):
            sys.stdout.write(Escape.OSC52.format(encoded))
            sys.stdout.flush()

    if sys.platform == "darwin":
        _run_tool(["pbcopy"], text)
        return

    if sys.platform == "win32":
        if text.isascii():
            _run_tool(["clip"], text)
            return
        # Non-ASCII goes through PowerShell as base64 on stdin: clip.exe reads
        # the console code page and would garble it, and putting a long
        # payload in the script argument hits the Windows command-line limit.
        script = (
            "$b=[Console]::In.ReadToEnd().Trim(); "
            "$t=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b)); "
            "Set-Clipboard -Value $t"
        )
        if _run_tool(["powershell", "-NoProfile", "-Command", script], encoded):
            return
        _run_tool(["clip"], text)
        return

    if os.environ.get("TERMUX_VERSION") and _run_tool(["termux-clipboard-set"], text):
        return

    if _on_wayland():
        if _run_tool(["wl-copy"], text):
            return
        if _run_tool(["xclip", "-selection", "clipboard"], text):
            return
        _run_tool(["xsel", "--clipboard", "--input"], text)
        return

    if _run_tool(["xclip", "-selection", "clipboard"], text):
        return
    _run_tool(["xsel", "--clipboard", "--input"], text)


def _on_wayland() -> bool:
    return (
        bool(os.environ.get("WAYLAND_DISPLAY")) or os.environ.get("XDG_SESSION_TYPE") == "wayland"
    )


def _run_tool(command: list[str], text: str) -> bool:
    if shutil.which(command[0]) is None:
        return False

    try:
        subprocess.run(
            command,
            input=text,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=True,
            timeout=5,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return False

    return True


def capture_tool(command: list[str]) -> bytes | None:
    """Run a command and return stdout bytes, or None if unavailable/failed."""
    if shutil.which(command[0]) is None:
        return None

    try:
        result = subprocess.run(
            command, check=True, timeout=5, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.SubprocessError):
        return None

    return result.stdout


def _capture_image(command: list[str]) -> tuple[bytes, str] | None:
    data = capture_tool(command)
    if not data:
        return None
    mime_type = _sniff_mime(data)
    if mime_type is None:
        return None
    return data, mime_type


def _applescript_string(path: str) -> str:
    """Escape a path for an AppleScript string literal (backslash and quote)."""
    return (
        path.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )


def _mac_image() -> tuple[bytes, str] | None:
    """Dump the clipboard's PNG flavor to a temp file via AppleScript."""
    if shutil.which("osascript") is None:
        return None

    fd, path = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    script = (
        f'set outFile to POSIX file "{_applescript_string(path)}"\n'
        "set fh to open for access outFile with write permission\n"
        "set eof fh to 0\n"
        "write (the clipboard as \u00abclass PNGf\u00bb) to fh\n"
        "close access fh\n"
    )
    try:
        subprocess.run(
            ["osascript", "-e", script],
            check=True,
            timeout=5,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        with open(path, "rb") as f:
            data = f.read()
    except (OSError, subprocess.SubprocessError):
        return None
    finally:
        with contextlib.suppress(OSError):
            os.unlink(path)

    mime_type = _sniff_mime(data)
    if mime_type is None:
        return None
    return data, mime_type


def _win_image() -> tuple[bytes, str] | None:
    """Read the clipboard image as PNG via PowerShell, base64 on stdout."""
    script = (
        "Add-Type -AssemblyName System.Drawing; "
        "$img = Get-Clipboard -Format Image; "
        "if ($img -ne $null) { "
        "$ms = New-Object System.IO.MemoryStream; "
        "$img.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png); "
        "Write-Output ([Convert]::ToBase64String($ms.ToArray())) }"
    )
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-STA", "-Command", script],
            check=True,
            timeout=10,
            capture_output=True,
            text=True,
            errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None

    try:
        data = base64.b64decode(result.stdout.strip())
    except (ValueError, binascii.Error):
        return None

    mime_type = _sniff_mime(data)
    if mime_type is None:
        return None
    return data, mime_type


def _sniff_mime(data: bytes) -> str | None:
    """Detect image MIME from magic bytes."""
    if not data:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    return None


#: The pre-rename spelling, kept because ``ctx.code.attachments`` imports it.
_capture_tool = capture_tool
