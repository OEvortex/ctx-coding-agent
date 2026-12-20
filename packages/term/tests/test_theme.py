"""Single hardcoded theme tests."""

from ctx.term import theme


class TestHardcodedTheme:
    def test_always_resolves_to_vx_dark(self, monkeypatch):
        monkeypatch.setenv("VX_THEME", "light")
        monkeypatch.setenv("COLORFGBG", "0;15")
        assert theme.resolve_theme() is theme.VX_DARK

    def test_apply_theme_defaults_to_vx_dark(self, monkeypatch):
        monkeypatch.delenv("NO_COLOR", raising=False)
        monkeypatch.setenv("TERM", "xterm-256color")
        assert theme.apply_theme() is theme.VX_DARK
        assert theme.current() is theme.VX_DARK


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


class TestSwarmPalette:
    def test_vx_dark_colours_the_board(self):
        palette = theme.VX_DARK.swarm
        assert palette.accent.startswith("\x1b[")
        assert palette.working != palette.waiting
        assert len(palette.people) >= 4
        assert len(set(palette.people)) == len(palette.people)

    def test_no_color_empties_the_board_palette(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        monkeypatch.delenv("TERM", raising=False)
        theme.apply_theme(theme.VX_DARK)
        try:
            palette = theme.current().swarm
            assert palette.accent == ""
            assert palette.people == ()
        finally:
            monkeypatch.delenv("NO_COLOR", raising=False)
            theme.apply_theme(theme.VX_DARK)
