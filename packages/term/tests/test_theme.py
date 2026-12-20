"""Theme resolution, the light palette, the registry and colour policy."""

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
    def test_no_argument_resolves_again(self, no_pin, monkeypatch):
        monkeypatch.setenv("VX_THEME", "light")
        assert theme.apply_theme() is theme.VX_LIGHT
        assert theme.current() is theme.VX_LIGHT

    def test_an_explicit_theme_wins_over_the_environment(self, no_pin, monkeypatch):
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


class TestSwarmPalette:
    def test_vx_dark_colours_the_board(self):
        palette = theme.VX_DARK.swarm
        assert palette.accent.startswith("\x1b[")
        assert palette.working != palette.waiting
        assert len(palette.people) >= 4
        assert len(set(palette.people)) == len(palette.people)
