"""The terminal escape enum is the shared source of sequence values."""

from ctx.term.escapes import Escape


def test_escape_values_and_templates():
    assert Escape.RESET == "\x1b[0m"
    assert Escape.HYPERLINK_CLOSE == "\x1b]8;;\x1b\\"
    assert Escape.CURSOR_POSITION.format(2, 3) == "\x1b[2;3H"
    assert Escape.FG_256.format(240) == "\x1b[38;5;240m"
    assert (
        Escape.HYPERLINK_OPEN.format("https://example.com") == "\x1b]8;;https://example.com\x1b\\"
    )
    assert Escape.MOUSE_ON.startswith("\x1b[?1000h")
    assert Escape.OSC52.format("abc") == "\x1b]52;c;abc\x07"
