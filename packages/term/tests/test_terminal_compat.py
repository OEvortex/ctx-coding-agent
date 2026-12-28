"""Terminal and environment capability detection across terminal families."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest
from ctx.term import terminal, theme

WIDGET_DEMO = Path(__file__).resolve().parents[1] / "examples" / "widget_demo.py"

_ENV_NAMES = (
    "TERM",
    "TERM_PROGRAM",
    "COLORTERM",
    "COLORFGBG",
    "NO_COLOR",
    "FORCE_COLOR",
    "CLICOLOR_FORCE",
    "KITTY_WINDOW_ID",
    "WT_SESSION",
    "ConEmuANSI",
    "VTE_VERSION",
    "VX_KEYBOARD_PROTOCOL",
    "VX_POINTER_SHAPES",
    "VX_THEME",
)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def _env(monkeypatch, **values):
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)


class TestKeyboardProtocolDetection:
    @pytest.mark.parametrize(
        "term",
        [
            "xterm-kitty",
            "wezterm",
            "foot",
            "ghostty",
            "alacritty",
            "contour",
            "rio",
            "xterm-direct-kitty",
        ],
    )
    def test_kitty_protocol_terminals_advertise_it(self, monkeypatch, term):
        _env(monkeypatch, TERM=term)
        assert terminal.keyboard_protocol_supported()

    @pytest.mark.parametrize(
        "program", ["kitty", "WezTerm", "ghostty", "iTerm.app", "rio", "Warp"]
    )
    def test_kitty_protocol_programs_advertise_it(self, monkeypatch, program):
        _env(monkeypatch, TERM="xterm-256color", TERM_PROGRAM=program)
        assert terminal.keyboard_protocol_supported()

    @pytest.mark.parametrize(
        "term", ["xterm-256color", "screen-256color", "tmux-256color", "vt100", "linux", "dumb"]
    )
    def test_legacy_and_degraded_terminals_do_not(self, monkeypatch, term):
        _env(monkeypatch, TERM=term)
        assert not terminal.keyboard_protocol_supported()

    def test_apple_terminal_does_not(self, monkeypatch):
        _env(monkeypatch, TERM="xterm-256color", TERM_PROGRAM="Apple_Terminal")
        assert not terminal.keyboard_protocol_supported()

    def test_the_override_wins_over_an_unknown_name(self, monkeypatch):
        _env(monkeypatch, TERM="xterm-256color", VX_KEYBOARD_PROTOCOL="1")
        assert terminal.keyboard_protocol_supported()
        _env(monkeypatch, TERM="xterm-kitty", VX_KEYBOARD_PROTOCOL="0")
        assert not terminal.keyboard_protocol_supported()


class TestPointerShapeDetection:
    def test_kitty_family_supports_pointer_shapes(self, monkeypatch):
        for env in (
            {"TERM": "xterm-kitty"},
            {"TERM": "foot"},
            {"TERM": "xterm-256color", "TERM_PROGRAM": "WezTerm"},
            {"TERM": "xterm-256color", "KITTY_WINDOW_ID": "1"},
        ):
            _env(monkeypatch, **env)
            assert terminal.pointer_shapes_supported(), env

    def test_legacy_terminals_do_not(self, monkeypatch):
        for env in (
            {"TERM": "xterm-256color"},
            {"TERM": "screen-256color", "TERM_PROGRAM": "Apple_Terminal"},
            {"TERM": "dumb"},
        ):
            _env(monkeypatch, **env)
            assert not terminal.pointer_shapes_supported(), env


class TestVteDetection:
    def test_old_vte_does_not_get_progress(self, monkeypatch):
        _env(monkeypatch, TERM="xterm-256color", VTE_VERSION="6002")
        assert not terminal._progress_supported()

    def test_new_vte_gets_progress(self, monkeypatch):
        _env(monkeypatch, TERM="xterm-256color", VTE_VERSION="6800")
        assert terminal._progress_supported()


class TestNoColorEmission:
    @pytest.mark.parametrize(
        "env", [{"TERM": "xterm-256color", "NO_COLOR": "1"}, {"TERM": "dumb"}]
    )
    def test_demo_plain_fallback_emits_no_sgr(self, env):
        run_env = {"PATH": "/usr/bin:/bin"}
        run_env.update(env)
        result = subprocess.run(
            [sys.executable, str(WIDGET_DEMO), "--cols", "40", "--rows", "8"],
            capture_output=True,
            text=True,
            env=run_env,
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
        assert "\x1b" not in result.stdout

    def test_theme_slots_follow_color_enabled(self, monkeypatch):
        _env(monkeypatch, TERM="xterm-256color", NO_COLOR="1")
        applied = theme.apply_theme(theme.VX_DARK)
        assert applied.statusline_style == ""
        _env(monkeypatch, TERM="xterm-256color", COLORTERM="truecolor")
        applied = theme.apply_theme(theme.VX_DARK)
        assert applied.statusline_style != ""
