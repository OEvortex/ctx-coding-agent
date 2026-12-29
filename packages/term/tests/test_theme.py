"""Theme resolution, the light palette, the registry and colour policy."""

import os
import re
import subprocess
import sys

import pytest
from ctx.term import cache, theme


@pytest.fixture(autouse=True)
def _dark_again():
    """Leave a colour-enabled vx-dark active, whatever a test switched to."""
    yield
    with pytest.MonkeyPatch.context() as patch:
        patch.delenv("NO_COLOR", raising=False)
        patch.setenv("TERM", "xterm-256color")
        theme.apply_theme(theme.VX_DARK)


@pytest.fixture
def colour(monkeypatch):
    """A terminal that takes colour, whatever the ambient environment says."""
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.setenv("TERM", "xterm-256color")


@pytest.fixture
def no_pin(monkeypatch):
    """No theme pin and no background hint in the environment."""
    monkeypatch.delenv("VX_THEME", raising=False)
    monkeypatch.delenv("COLORFGBG", raising=False)


class TestColorEnabled:
    @staticmethod
    def _env(monkeypatch, **values):
        for name in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE", "TERM"):
            monkeypatch.delenv(name, raising=False)
        for name, value in values.items():
            monkeypatch.setenv(name, value)

    def test_colour_by_default(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color")
        assert theme.color_enabled() is True

    def test_dumb_terminal_has_no_colour(self, monkeypatch):
        self._env(monkeypatch, TERM="dumb")
        assert theme.color_enabled() is False

    def test_no_color_any_value_disables(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color", NO_COLOR="1")
        assert theme.color_enabled() is False

    def test_an_empty_no_color_is_ignored(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color", NO_COLOR="")
        assert theme.color_enabled() is True

    def test_force_color_beats_no_color_and_dumb(self, monkeypatch):
        self._env(monkeypatch, TERM="dumb", NO_COLOR="1", FORCE_COLOR="1")
        assert theme.color_enabled() is True

    def test_clicolor_force_beats_no_color(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color", NO_COLOR="1", CLICOLOR_FORCE="1")
        assert theme.color_enabled() is True

    def test_force_color_zero_is_not_force(self, monkeypatch):
        self._env(monkeypatch, TERM="xterm-256color", NO_COLOR="1", FORCE_COLOR="0")
        assert theme.color_enabled() is False


class TestPalettes:
    def test_both_built_ins_ship(self):
        assert theme.VX_DARK.name == "vx-dark" and theme.VX_DARK.light is False
        assert theme.VX_LIGHT.name == "vx-light" and theme.VX_LIGHT.light is True
        assert theme.VX_DARK.divider_style != theme.VX_LIGHT.divider_style

    def test_the_light_palette_is_darker_ink_on_light(self):
        # Slots are 256-colour foregrounds; the light palette uses the upper
        # (dark-on-white) half of the ramp where the dark one uses the lower.
        assert theme.VX_LIGHT.dim_style != theme.VX_DARK.dim_style


class TestResolveTheme:
    def test_dark_by_default(self, no_pin):
        assert theme.resolve_theme() is theme.VX_DARK

    def test_vx_theme_pins_light(self, no_pin, monkeypatch):
        monkeypatch.setenv("VX_THEME", "light")
        assert theme.resolve_theme() is theme.VX_LIGHT
        monkeypatch.setenv("VX_THEME", "vx-light")
        assert theme.resolve_theme() is theme.VX_LIGHT

    def test_a_theme_name_ending_in_light_pins_light(self, no_pin, monkeypatch):
        monkeypatch.setenv("VX_THEME", "solarized-light")
        assert theme.resolve_theme() is theme.VX_LIGHT

    def test_any_other_pin_is_dark(self, no_pin, monkeypatch):
        monkeypatch.setenv("VX_THEME", "dracula")
        assert theme.resolve_theme() is theme.VX_DARK

    def test_a_light_background_hint_picks_light(self, no_pin, monkeypatch):
        monkeypatch.setenv("COLORFGBG", "0;15")
        assert theme.resolve_theme() is theme.VX_LIGHT

    def test_a_dark_background_hint_picks_dark(self, no_pin, monkeypatch):
        monkeypatch.setenv("COLORFGBG", "15;0")
        assert theme.resolve_theme() is theme.VX_DARK

    def test_an_unparseable_hint_is_dark(self, no_pin, monkeypatch):
        monkeypatch.setenv("COLORFGBG", "nonsense")
        assert theme.resolve_theme() is theme.VX_DARK

    def test_the_pin_beats_the_hint(self, no_pin, monkeypatch):
        monkeypatch.setenv("VX_THEME", "dark")
        monkeypatch.setenv("COLORFGBG", "0;15")
        assert theme.resolve_theme() is theme.VX_DARK


class TestApplyTheme:
    def test_no_argument_resolves_again(self, no_pin, colour, monkeypatch):
        monkeypatch.setenv("VX_THEME", "light")
        assert theme.apply_theme() is theme.VX_LIGHT
        assert theme.current() is theme.VX_LIGHT

    def test_an_explicit_theme_wins_over_the_environment(self, no_pin, colour, monkeypatch):
        monkeypatch.setenv("VX_THEME", "light")
        assert theme.apply_theme(theme.VX_DARK) is theme.VX_DARK
        assert theme.current() is theme.VX_DARK

    def test_no_color_empties_every_slot(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        applied = theme.apply_theme(theme.VX_LIGHT)
        assert applied is theme.current()
        assert applied.divider_style == "" and applied.link_style == ""
        assert applied.syntax.keyword_style == ""
        assert applied.swarm.accent == "" and applied.swarm.people == ()

    def test_switching_bumps_the_paint_generation(self):
        before = cache.generation()
        theme.apply_theme(theme.VX_LIGHT)
        assert cache.generation() > before


class TestRegistry:
    def test_apply_named_switches_the_built_ins(self, colour):
        assert theme.apply_named("light") is theme.VX_LIGHT
        assert theme.apply_named("vx-dark") is theme.VX_DARK
        assert theme.apply_named("") is theme.VX_DARK
        assert theme.current() is theme.VX_DARK

    def test_apply_named_rejects_an_unknown_theme(self):
        with pytest.raises(ValueError, match="Unknown theme: nope"):
            theme.apply_named("nope")

    def test_list_themes_lists_the_built_ins_first(self):
        listed = theme.list_themes()
        assert listed[:2] == [("vx-dark", "vx dark"), ("vx-light", "vx light")]

    def test_make_theme_builds_truecolor_slots(self):
        built = theme.make_theme("folio", {"fg": "#102030", "bg": "#ffffff", "accent": "#ff0000"})
        assert built is not None
        assert built.name == "folio" and built.light is True
        assert built.hint_style == "\x1b[38;2;16;32;48m"
        assert built.user_card_marker_style == "\x1b[38;2;255;0;0m"

    def test_make_theme_needs_colours(self):
        assert theme.make_theme("empty", {}) is None

    def test_a_host_source_feeds_apply_named_and_theme_list(self, colour):
        def lookup(name):
            return {"fg": "#ffffff", "accent": "#00ff00"} if name == "folio" else None

        theme.set_theme_source(lookup, lambda: [("folio", "Folio")])
        try:
            assert theme.apply_named("folio").name == "folio"
            assert ("folio", "Folio") in theme.list_themes()
            with pytest.raises(ValueError):
                theme.apply_named("unregistered")
        finally:
            theme.set_theme_source(None)
        assert theme.list_themes() == [("vx-dark", "vx dark"), ("vx-light", "vx light")]


class TestStyle:
    def test_a_role_is_returned_as_is(self, colour):
        theme.apply_theme(theme.VX_DARK)
        assert theme.style("dim_style") == theme.VX_DARK.dim_style

    def test_bold_prefixes_the_slot(self, colour):
        theme.apply_theme(theme.VX_DARK)
        assert theme.style("dim_style", bold=True) == "\x1b[1m" + theme.VX_DARK.dim_style

    def test_an_already_bold_slot_is_not_bolded_again(self, colour):
        theme.apply_theme(theme.VX_DARK)
        assert theme.style("tag_style", bold=True) == theme.VX_DARK.tag_style

    def test_no_colours_means_no_style(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        theme.apply_theme(theme.VX_DARK)
        assert theme.style("dim_style", bold=True) == ""

    def test_an_unknown_role_is_empty(self, colour):
        assert theme.style("no_such_slot") == ""


class TestSwarmPalette:
    def test_vx_dark_colours_the_board(self):
        palette = theme.VX_DARK.swarm
        assert palette.accent.startswith("\x1b[")
        assert palette.working != palette.waiting
        assert len(palette.people) >= 4
        assert len(set(palette.people)) == len(palette.people)


class TestDiffSlots:
    def test_both_built_ins_tint_added_and_removed_rows(self):
        for palette in (theme.VX_DARK, theme.VX_LIGHT):
            assert palette.diff_added_bg_style.startswith("\x1b[48;")
            assert palette.diff_removed_bg_style.startswith("\x1b[48;")
            assert palette.diff_gutter_style.startswith("\x1b[38;")

    def test_the_slots_are_defaulted_so_older_constructors_build(self):
        from dataclasses import fields

        for name in ("diff_added_bg_style", "diff_removed_bg_style", "diff_gutter_style"):
            field = next(item for item in fields(theme.Theme) if item.name == name)
            assert field.default == ""

    def test_make_theme_derives_tints_from_the_host_palette(self):
        built = theme.make_theme(
            "folio", {"fg": "#ffffff", "bg": "#000000", "diff_added_bg": "#001100"}
        )
        assert built is not None
        assert built.diff_added_bg_style == "\x1b[48;2;0;17;0m"
        assert built.diff_removed_bg_style == "\x1b[48;2;58;24;28m"
        light = theme.make_theme("folio-light", {"fg": "#111111", "bg": "#ffffff"})
        assert light is not None and light.diff_added_bg_style == "\x1b[48;2;227;245;230m"

    def test_no_colour_empties_the_diff_slots(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        applied = theme.apply_theme(theme.VX_DARK)
        assert applied.diff_added_bg_style == ""
        assert applied.diff_removed_bg_style == ""
        assert applied.diff_gutter_style == ""


def test_bold_is_not_masked_by_a_one_in_an_extended_colour(colour):
    from dataclasses import replace

    old = theme.current()
    try:
        plain_one = replace(theme.VX_DARK, dim_style="\x1b[38;5;1m")
        theme.apply_theme(plain_one)
        assert theme.style("dim_style", bold=True) == "\x1b[1m\x1b[38;5;1m"
        truecolor = replace(theme.VX_DARK, dim_style="\x1b[38;2;1;1;1m")
        theme.apply_theme(truecolor)
        assert theme.style("dim_style", bold=True) == "\x1b[1m\x1b[38;2;1;1;1m"
        already = replace(theme.VX_DARK, dim_style="\x1b[1;38;5;1m")
        theme.apply_theme(already)
        assert theme.style("dim_style", bold=True) == "\x1b[1;38;5;1m"
    finally:
        theme.apply_theme(old)


def _default_slot(env_overrides):
    env = dict(os.environ)
    for name in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE", "VX_THEME", "COLORFGBG"):
        env.pop(name, None)
    env.update(env_overrides)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "from ctx.term import theme; print(repr(theme.current().statusline_style))",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_default_active_theme_is_plain_under_no_color():
    assert _default_slot({"TERM": "xterm-256color", "NO_COLOR": "1"}) == "''"


def test_default_active_theme_is_plain_under_dumb_term():
    assert _default_slot({"TERM": "dumb"}) == "''"


def test_default_active_theme_keeps_colour_on_a_colour_terminal():
    assert _default_slot({"TERM": "xterm-256color"}) != "''"


def _all_style_slots(applied):
    slots = [getattr(applied, name) for name in theme._STYLE_FIELDS]
    slots += [getattr(applied.syntax, f.name) for f in theme.fields(applied.syntax)]
    slots += [
        getattr(applied.swarm, f.name) for f in theme.fields(applied.swarm) if f.name != "people"
    ]
    slots += list(applied.swarm.people)
    return slots


def test_basic_colour_terminal_downgrades_theme_slots(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("COLORTERM", raising=False)
    applied = theme.apply_theme(theme.VX_DARK)
    assert "38;5;" not in applied.statusline_style
    assert "38;5;" not in applied.diff_gutter_style
    assert "48;2;" not in applied.diff_added_bg_style
    assert re.fullmatch(r"\x1b\[(3[0-7]|9[0-7])m", applied.statusline_style)
    assert re.fullmatch(r"\x1b\[(40|4[1-7]|10[0-7])m", applied.diff_added_bg_style)
    for slot in _all_style_slots(applied):
        assert (
            "38;2;" not in slot
            and "38;5;" not in slot
            and "48;2;" not in slot
            and "48;5;" not in slot
        )


def test_truecolor_theme_slots_downgrade_on_a_16_colour_terminal(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.delenv("COLORTERM", raising=False)
    built = theme.make_theme("folio", {"fg": "#102030", "bg": "#ffffff", "accent": "#ff0000"})
    assert built is not None
    applied = theme.apply_theme(built)
    for slot in _all_style_slots(applied):
        assert "38;2;" not in slot and "48;2;" not in slot


def test_force_color_keeps_the_basic_palette_on_a_16_colour_term(monkeypatch):
    monkeypatch.setenv("TERM", "xterm")
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("COLORTERM", raising=False)
    applied = theme.apply_theme(theme.VX_DARK)
    assert re.fullmatch(r"\x1b\[(3[0-7]|9[0-7])m", applied.statusline_style)


def test_default_active_theme_downgrades_on_a_basic_colour_terminal():
    slot = _default_slot({"TERM": "xterm"})
    assert "38;5;" not in slot
