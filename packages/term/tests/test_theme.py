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
