"""Terminal escape sequences and templates used across ctx.term."""

from __future__ import annotations

import re
from enum import StrEnum


class Ascii(StrEnum):
    """ASCII control characters used in terminal streams."""

    NUL = "\x00"
    ETX = "\x03"
    BEL = "\x07"
    BS = "\x08"
    TAB = "\x09"
    LF = "\x0a"
    VT = "\x0b"
    FF = "\x0c"
    CR = "\x0d"
    ESC = "\x1b"
    DEL = "\x7f"


class Escape(StrEnum):
    """ANSI/CSI/OSC escape sequences used by the terminal renderers."""

    ESC = "\x1b"
    BEL = "\x07"
    ST = "\x1b\\"
    CSI = "\x1b["
    OSC = "\x1b]"
    SS3 = "\x1bO"

    RESET = "\x1b[0m"
    RESET_SHORT = "\x1b[m"
    BOLD = "\x1b[1m"
    DIM = "\x1b[2m"
    ITALIC = "\x1b[3m"
    UNDERLINE = "\x1b[4m"
    BLINK = "\x1b[5m"
    RAPID_BLINK = "\x1b[6m"
    REVERSE = "\x1b[7m"
    HIDDEN = "\x1b[8m"
    STRIKE = "\x1b[9m"
    FONT_PRIMARY = "\x1b[10m"
    FONT_ALTERNATE_1 = "\x1b[11m"
    FONT_ALTERNATE_2 = "\x1b[12m"
    FONT_ALTERNATE_3 = "\x1b[13m"
    FONT_ALTERNATE_4 = "\x1b[14m"
    FONT_ALTERNATE_5 = "\x1b[15m"
    FONT_ALTERNATE_6 = "\x1b[16m"
    FONT_ALTERNATE_7 = "\x1b[17m"
    FONT_ALTERNATE_8 = "\x1b[18m"
    FONT_ALTERNATE_9 = "\x1b[19m"
    DOUBLE_UNDERLINE = "\x1b[21m"
    DIM_OFF = "\x1b[22m"
    ITALIC_OFF = "\x1b[23m"
    UNDERLINE_OFF = "\x1b[24m"
    BLINK_OFF = "\x1b[25m"
    REVERSE_OFF = "\x1b[27m"
    HIDDEN_OFF = "\x1b[28m"
    STRIKE_OFF = "\x1b[29m"
    FG_DEFAULT = "\x1b[39m"
    BG_DEFAULT = "\x1b[49m"
    FRAMED = "\x1b[51m"
    ENCIRCLED = "\x1b[52m"
    OVERLINE = "\x1b[53m"
    FRAMED_OFF = "\x1b[54m"
    OVERLINE_OFF = "\x1b[55m"
    UNDERLINE_256 = "\x1b[58;5;{}m"
    UNDERLINE_TRUE = "\x1b[58;2;{};{};{}m"
    UNDERLINE_DEFAULT = "\x1b[59m"

    CLEAR_SCREEN = "\x1b[2J"
    ERASE_DISPLAY_TO_END = "\x1b[0J"
    ERASE_DISPLAY_TO_START = "\x1b[1J"
    ERASE_DISPLAY_SCROLLBACK = "\x1b[3J"
    CURSOR_HOME = "\x1b[H"
    CLEAR_AND_HOME = "\x1b[2J\x1b[H"
    ERASE_LINE = "\x1b[K"
    ERASE_LINE_TO_START = "\x1b[1K"
    ERASE_LINE_ALL = "\x1b[2K"
    ERASE_CHARACTERS = "\x1b[{}X"
    CURSOR_POSITION = "\x1b[{};{}H"
    CURSOR_ROW = "\x1b[{};1H"
    CURSOR_UP = "\x1b[{}A"
    CURSOR_DOWN = "\x1b[{}B"
    CURSOR_FORWARD = "\x1b[{}C"
    CURSOR_BACK = "\x1b[{}D"
    CURSOR_NEXT_LINE = "\x1b[{}E"
    CURSOR_PREV_LINE = "\x1b[{}F"
    CURSOR_COLUMN = "\x1b[{}G"
    CURSOR_TO_ROW = "\x1b[{}d"
    SAVE_CURSOR_DEC = "\x1b7"
    RESTORE_CURSOR_DEC = "\x1b8"
    SAVE_CURSOR = "\x1b[s"
    RESTORE_CURSOR = "\x1b[u"
    INDEX = "\x1bD"
    REVERSE_INDEX = "\x1bM"
    NEXT_LINE = "\x1bE"
    INSERT_LINES = "\x1b[{}L"
    DELETE_LINES = "\x1b[{}M"
    INSERT_CHARS = "\x1b[{}@"
    DELETE_CHARS = "\x1b[{}P"
    SCROLL_UP = "\x1b[{}S"
    SCROLL_DOWN = "\x1b[{}T"
    SCROLL_REGION = "\x1b[{};{}r"

    SYNC_ON = "\x1b[?2026h"
    SYNC_OFF = "\x1b[?2026l"
    CURSOR_HIDE = "\x1b[?25l"
    CURSOR_SHOW = "\x1b[?25h"
    MOUSE_ON = "\x1b[?1000h\x1b[?1002h\x1b[?1003h\x1b[?1015h\x1b[?1006h"
    MOUSE_OFF = "\x1b[?1006l\x1b[?1015l\x1b[?1003l\x1b[?1002l\x1b[?1000l"
    MOUSE_PIXELS_ON = "\x1b[?1016h"
    MOUSE_PIXELS_OFF = "\x1b[?1016l"
    WRAP_OFF = "\x1b[?7l"
    WRAP_ON = "\x1b[?7h"
    ALT_SCREEN_ON = "\x1b[?1049h"
    ALT_SCREEN_OFF = "\x1b[?1049l"
    PASTE_ON = "\x1b[?2004h"
    PASTE_OFF = "\x1b[?2004l"
    FOCUS_ON = "\x1b[?1004h"
    FOCUS_OFF = "\x1b[?1004l"
    APP_CURSOR_KEYS_ON = "\x1b[?1h"
    APP_CURSOR_KEYS_OFF = "\x1b[?1l"
    CURSOR_BLINK_ON = "\x1b[?12h"
    CURSOR_BLINK_OFF = "\x1b[?12l"
    ORIGIN_MODE_ON = "\x1b[?6h"
    ORIGIN_MODE_OFF = "\x1b[?6l"
    REVERSE_VIDEO_ON = "\x1b[?5h"
    REVERSE_VIDEO_OFF = "\x1b[?5l"
    INSERT_MODE_ON = "\x1b[4h"
    INSERT_MODE_OFF = "\x1b[4l"
    KEYPAD_APPLICATION_ON = "\x1b="
    KEYPAD_NUMERIC_ON = "\x1b>"
    CURSOR_STYLE = "\x1b[{} q"
    CURSOR_TAB_FORWARD = "\x1b[{}I"
    CURSOR_TAB_BACKWARD = "\x1b[{}Z"
    TAB_CLEAR = "\x1b[{}g"

    KEYBOARD_PUSH = "\x1b[>{}u"
    KEYBOARD_POP = "\x1b[<u"
    TITLE_SET = "\x1b]0;{}\x07"
    TITLE_CLEAR = "\x1b]0;\x07"
    ICON_NAME_SET = "\x1b]1;{}\x07"
    ICON_NAME_CLEAR = "\x1b]1;\x07"
    WINDOW_TITLE_SET = "\x1b]2;{}\x07"
    WINDOW_TITLE_CLEAR = "\x1b]2;\x07"
    PALETTE_SET = "\x1b]4;{};{}\x07"
    PALETTE_QUERY = "\x1b]4;{};?\x07"
    WORKING_DIRECTORY_SET = "\x1b]7;{}\x07"
    PROGRESS_SET = "\x1b]9;4;1;{}\x07"
    PROGRESS_CLEAR = "\x1b]9;4;0\x07"
    NOTIFY_OSC9 = "\x1b]9;{}\x07"
    FOREGROUND_COLOR_SET = "\x1b]10;{}\x07"
    FOREGROUND_COLOR_QUERY = "\x1b]10;?\x07"
    BACKGROUND_COLOR_SET = "\x1b]11;{}\x07"
    BACKGROUND_COLOR_QUERY = "\x1b]11;?\x07"
    CURSOR_COLOR_SET = "\x1b]12;{}\x07"
    CURSOR_COLOR_QUERY = "\x1b]12;?\x07"
    SEMANTIC_PROMPT_START = "\x1b]133;A\x07"
    SEMANTIC_PROMPT_COMMAND_START = "\x1b]133;B\x07"
    SEMANTIC_OUTPUT_START = "\x1b]133;C\x07"
    SEMANTIC_COMMAND_END = "\x1b]133;D\x07"
    POINTER_SET = "\x1b]22;{}\x07"
    POINTER_RESET = "\x1b]22;default\x07"
    NOTIFY_OSC777 = "\x1b]777;notify;{};{}\x07"
    CELL_SIZE_QUERY = "\x1b[16t"
    CPR_QUERY = "\x1b[6n"
    DSR_QUERY = "\x1b[5n"
    DA1_QUERY = "\x1b[c"
    DA2_QUERY = "\x1b[>c"
    DA3_QUERY = "\x1b[=c"
    TEXT_AREA_QUERY = "\x1b[18t"
    PIXEL_AREA_QUERY = "\x1b[14t"
    XTVERSION_QUERY = "\x1b[>0q"
    DECRQSS_QUERY = "\x1bP$q{}\x1b\\"
    XTGETTCAP_QUERY = "\x1bP+q{}\x1b\\"

    HYPERLINK_PREFIX = "\x1b]8;;"
    HYPERLINK_OPEN = "\x1b]8;;{}\x1b\\"
    HYPERLINK_CLOSE = "\x1b]8;;\x1b\\"
    HYPERLINK_CLOSE_BEL = "\x1b]8;;\x07"
    FG_TRUE = "\x1b[38;2;{};{};{}m"
    BG_TRUE = "\x1b[48;2;{};{};{}m"
    FG_256 = "\x1b[38;5;{}m"
    BG_256 = "\x1b[48;5;{}m"
    SGR = "\x1b[{}m"

    PASTE_START = "\x1b[200~"
    PASTE_END = "\x1b[201~"
    SHIFT_TAB = "\x1b[Z"
    KEY_UP = "\x1b[A"
    KEY_DOWN = "\x1b[B"
    KEY_RIGHT = "\x1b[C"
    KEY_LEFT = "\x1b[D"
    KEY_UP_APP = "\x1bOA"
    KEY_DOWN_APP = "\x1bOB"
    KEY_RIGHT_APP = "\x1bOC"
    KEY_LEFT_APP = "\x1bOD"
    KEY_HOME = "\x1b[H"
    KEY_END = "\x1b[F"
    KEY_HOME_APP = "\x1bOH"
    KEY_END_APP = "\x1bOF"
    KEY_INSERT = "\x1b[2~"
    KEY_DELETE = "\x1b[3~"
    KEY_PAGE_UP = "\x1b[5~"
    KEY_PAGE_DOWN = "\x1b[6~"
    FOCUS_IN = "\x1b[I"
    FOCUS_OUT = "\x1b[O"
    MODIFIED_KEY = "\x1b[1;{}{}"
    X10_MOUSE = "\x1b[M"
    CSI_KEY = "\x1b[{}u"
    OSC52 = "\x1b]52;c;{}\x07"

    SIXEL_OPAQUE = "\x1bP0;0;0q"
    SIXEL_TRANSPARENT = "\x1bP0;1;0q"
    KITTY_GRAPHICS = "\x1b_G"
    ITERM_IMAGE = "\x1b]1337;File=inline={};size={};"
    PROBE = "\x1b[16t\x1b[c\x1b[?u"
    RIS = "\x1bc"
    DECALN = "\x1b#8"
    CHARSET_DEFAULT = "\x1b(B"
    DCS = "\x1bP"
    APC = "\x1b_"
    PM = "\x1b^"
    SOS = "\x1bX"

    DIFF_ADDED_TINT = "\x1b[48;2;22;52;32m"
    DIFF_REMOVED_TINT = "\x1b[48;2;58;24;28m"


_ESC = re.escape(Escape.ESC)
_BEL = re.escape(Escape.BEL)

ANSI_RE = re.compile(rf"{_ESC}\[[0-9;:?]*[ -/]*[@-~]")
OSC_RE = re.compile(rf"{_ESC}\][^{_BEL}{_ESC}]*(?:{_BEL}|{_ESC}\\)")
ANY_ESCAPE_RE = re.compile(
    rf"{_ESC}\[[0-9;:?]*[ -/]*[@-~]|{_ESC}\][^{_BEL}{_ESC}]*(?:{_BEL}|{_ESC}\\)"
)
SGR_RE = re.compile(rf"{_ESC}\[[0-9;]*m")
ANSI_ESCAPE_RE = re.compile(rf"{_ESC}\[[0-9;]*[a-zA-Z]|{_ESC}\][^{_BEL}]*{_BEL}|{_ESC}[()][AB012]")
INLINE_PLAIN_RUN_RE = re.compile(rf"[^\\`!\[&<*_~hw\x00{_ESC}]+")
FOREIGN_ESCAPE_RE = re.compile(rf"{_ESC}(?!\[[0-9;:]*m)(?!\]8;;)(?!\\)")

CELL_SIZE_RE = re.compile(rb"\x1b\[6;(\d+);(\d+)t")
CPR_RE = re.compile(rb"\x1b\[\??(\d+);(\d+)R")
DA1_RE = re.compile(rb"\x1b\[\?([0-9;]*)c")
KITTY_CAPS_RE = re.compile(rb"\x1b\[\?(\d+)u")

__all__ = [
    "ANSI_ESCAPE_RE",
    "ANSI_RE",
    "ANY_ESCAPE_RE",
    "CELL_SIZE_RE",
    "CPR_RE",
    "DA1_RE",
    "FOREIGN_ESCAPE_RE",
    "INLINE_PLAIN_RUN_RE",
    "KITTY_CAPS_RE",
    "OSC_RE",
    "SGR_RE",
    "Ascii",
    "Escape",
]
