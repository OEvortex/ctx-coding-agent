"""The terminal escape enum is the shared source of sequence values."""

import re
from pathlib import Path

from ctx.term.utility import Ascii, Escape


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


def test_extended_escape_sequences():
    assert Escape.CURSOR_UP.format(3) == "\x1b[3A"
    assert Escape.CURSOR_DOWN.format(2) == "\x1b[2B"
    assert Escape.CURSOR_FORWARD.format(4) == "\x1b[4C"
    assert Escape.CURSOR_BACK.format(1) == "\x1b[1D"
    assert Escape.CURSOR_NEXT_LINE.format(2) == "\x1b[2E"
    assert Escape.CURSOR_PREV_LINE.format(1) == "\x1b[1F"
    assert Escape.CURSOR_COLUMN.format(10) == "\x1b[10G"
    assert Escape.CURSOR_TO_ROW.format(5) == "\x1b[5d"
    assert Escape.ERASE_DISPLAY_TO_END == "\x1b[0J"
    assert Escape.ERASE_LINE_TO_START == "\x1b[1K"
    assert Escape.ERASE_CHARACTERS.format(6) == "\x1b[6X"
    assert Escape.INSERT_LINES.format(2) == "\x1b[2L"
    assert Escape.DELETE_CHARS.format(3) == "\x1b[3P"
    assert Escape.SCROLL_REGION.format(2, 20) == "\x1b[2;20r"
    assert Escape.BLINK == "\x1b[5m"
    assert Escape.RAPID_BLINK == "\x1b[6m"
    assert Escape.HIDDEN == "\x1b[8m"
    assert Escape.DOUBLE_UNDERLINE == "\x1b[21m"
    assert Escape.OVERLINE == "\x1b[53m"
    assert Escape.UNDERLINE_256.format(4) == "\x1b[58;5;4m"
    assert Escape.UNDERLINE_TRUE.format(1, 2, 3) == "\x1b[58;2;1;2;3m"
    assert Escape.FONT_ALTERNATE_9 == "\x1b[19m"
    assert Escape.CURSOR_STYLE.format(2) == "\x1b[2 q"
    assert Escape.APP_CURSOR_KEYS_ON == "\x1b[?1h"
    assert Escape.ORIGIN_MODE_OFF == "\x1b[?6l"
    assert Escape.KEYPAD_APPLICATION_ON == "\x1b="
    assert Escape.TAB_CLEAR.format(3) == "\x1b[3g"
    assert Escape.DSR_QUERY == "\x1b[5n"
    assert Escape.DA1_QUERY == "\x1b[c"
    assert Escape.DA2_QUERY == "\x1b[>c"
    assert Escape.TEXT_AREA_QUERY == "\x1b[18t"
    assert Escape.PIXEL_AREA_QUERY == "\x1b[14t"
    assert Escape.DECRQSS_QUERY.format("m") == "\x1bP$qm\x1b\\"
    assert Escape.XTGETTCAP_QUERY.format("Co") == "\x1bP+qCo\x1b\\"
    assert Escape.KEY_UP == "\x1b[A"
    assert Escape.KEY_DOWN_APP == "\x1bOB"
    assert Escape.KEY_HOME == "\x1b[H"
    assert Escape.KEY_DELETE == "\x1b[3~"
    assert Escape.FOCUS_IN == "\x1b[I"
    assert Escape.MODIFIED_KEY.format(5, "D") == "\x1b[1;5D"
    assert Escape.ICON_NAME_SET.format("ctx") == "\x1b]1;ctx\x07"
    assert Escape.WINDOW_TITLE_CLEAR == "\x1b]2;\x07"
    assert Escape.PALETTE_SET.format(1, "rgb:ff/00/00") == "\x1b]4;1;rgb:ff/00/00\x07"
    assert Escape.WORKING_DIRECTORY_SET.format("file:///tmp") == "\x1b]7;file:///tmp\x07"
    assert Escape.FOREGROUND_COLOR_QUERY == "\x1b]10;?\x07"
    assert Escape.BACKGROUND_COLOR_SET.format("#000000") == "\x1b]11;#000000\x07"
    assert Escape.CURSOR_COLOR_QUERY == "\x1b]12;?\x07"
    assert Escape.SEMANTIC_PROMPT_START == "\x1b]133;A\x07"
    assert Escape.SEMANTIC_COMMAND_END == "\x1b]133;D\x07"
    assert Escape.RIS == "\x1bc"
    assert Escape.DECALN == "\x1b#8"
    assert Escape.CHARSET_DEFAULT == "\x1b(B"
    assert Escape.DCS == "\x1bP"
    assert Escape.APC == "\x1b_"
    assert Escape.PM == "\x1b^"
    assert Escape.SOS == "\x1bX"


def test_ascii_control_characters():
    assert Ascii.ESC == Escape.ESC
    assert Ascii.BEL == Escape.BEL
    assert Ascii.CR == "\r"
    assert Ascii.LF == "\n"
    assert Ascii.TAB == "\t"


def test_no_raw_escape_sequences_outside_utility_module():
    root = Path(__file__).resolve().parents[3]
    targets = [
        *sorted((root / "packages/term/src/ctx/term").rglob("*.py")),
        *sorted((root / "packages/code/src").rglob("*.py")),
    ]
    raw = re.compile(r"\\x1[bB]|\\033|\\u001[bB]|\x1b")
    violations = []
    for path in targets:
        if path.name == "utility.py":
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            if raw.search(line):
                violations.append(f"{path.relative_to(root)}:{number}")
    assert violations == []
