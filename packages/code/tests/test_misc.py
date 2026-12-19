"""Misc vx bits: brand constants and splash frame shape."""

import time

from ctx.code import brand


class TestBrand:
    def test_program_name(self):
        assert brand.PROGRAM_NAME == "ctx-agent"

    def test_version_matches_pyproject(self):
        # Keep in sync with packages/code/pyproject.toml.
        assert brand.VERSION == "2.0.2"

    def test_italic_brand(self):
        assert brand.ITALIC_BRAND == "𝒗x"


class TestGitBranchCache:
    def test_stale_label_survives_a_refresh(self, monkeypatch, tmp_path):
        # The hint row reads this every frame; blanking it while ``git status``
        # runs was the bottom-bar flicker, so an aged entry must keep serving
        # its last label until the worker lands a new one.
        from ctx.code.tui import app_helpers

        monkeypatch.setattr(app_helpers, "_read_git_branch", lambda cwd: "main*")
        app_helpers._BRANCH_STATE.clear()
        app_helpers._BRANCH_PENDING.clear()
        cwd = str(tmp_path)
        try:
            assert app_helpers._git_branch(cwd) is None  # first call only kicks the fetch
            for _ in range(200):
                if cwd in app_helpers._BRANCH_STATE:
                    break
                time.sleep(0.01)
            assert app_helpers._git_branch(cwd) == "main*"
            app_helpers._BRANCH_STATE[cwd] = (
                "main*",
                time.monotonic() - app_helpers._BRANCH_TTL - 1,
            )
            assert app_helpers._git_branch(cwd) == "main*"
        finally:
            app_helpers._BRANCH_STATE.pop(cwd, None)
            app_helpers._BRANCH_PENDING.discard(cwd)
