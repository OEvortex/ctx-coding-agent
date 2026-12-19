"""vx preferences: stored in ctx.db, migrated from the old JSON file."""

import json

import pytest
from ctx.code import prefs


@pytest.fixture
def prefs_store(tmp_path, monkeypatch):
    """An isolated ctx.db for this test."""
    from ctx.core import store

    monkeypatch.setattr(store, "db_path", lambda: tmp_path / "ctx.db")
    monkeypatch.setattr(prefs, "_LEGACY_CHECKED", False)
    return store


def stored(store) -> dict:
    raw = store.get_meta(prefs._PREF_KEY)
    return json.loads(raw) if raw else {}


def seed(store, value) -> None:
    store.set_meta(prefs._PREF_KEY, value if isinstance(value, str) else json.dumps(value))


class TestDefaults:
    def test_history_rows_default_zero(self, prefs_store):
        assert prefs.history_rows() == prefs.DEFAULT_HISTORY_ROWS == 0


class TestRoundTrip:
    def test_set_and_read_history_rows(self, prefs_store):
        prefs.set_history_rows(5000)
        assert prefs.history_rows() == 5000
        assert stored(prefs_store)["history_rows"] == 5000

    def test_negative_clamped_to_zero(self, prefs_store):
        prefs.set_history_rows(-5)
        assert prefs.history_rows() == 0

    def test_preserves_other_keys(self, prefs_store):
        seed(prefs_store, {"other": 1})
        prefs.set_history_rows(100)
        data = stored(prefs_store)
        assert data["other"] == 1 and data["history_rows"] == 100


class TestCorrupt:
    def test_bad_json_returns_defaults(self, prefs_store):
        seed(prefs_store, "{not json")
        assert prefs.history_rows() == 0

    def test_non_dict_json_returns_defaults(self, prefs_store):
        seed(prefs_store, "[1,2]")
        assert prefs.history_rows() == 0

    def test_wrong_type_history_falls_back(self, prefs_store):
        seed(prefs_store, {"history_rows": "lots"})
        assert prefs.history_rows() == 0


class TestLegacyMigration:
    def test_the_old_json_file_is_imported_and_removed(self, prefs_store, tmp_path):
        legacy = tmp_path / "vx-prefs.json"
        legacy.write_text(json.dumps({"history_rows": 500, "sidebar_plan_open": False}))

        assert prefs.history_rows() == 500
        assert prefs.sidebar_folds()[0] is False
        assert not legacy.exists()

    def test_the_database_wins_on_a_conflict(self, prefs_store, tmp_path):
        seed(prefs_store, {"history_rows": 100})
        (tmp_path / "vx-prefs.json").write_text(json.dumps({"history_rows": 500, "other": 1}))

        assert prefs.history_rows() == 100
        assert stored(prefs_store)["other"] == 1

    def test_a_corrupt_legacy_file_is_left_alone(self, prefs_store, tmp_path):
        legacy = tmp_path / "vx-prefs.json"
        legacy.write_text("{not json")

        assert prefs.history_rows() == 0
        assert legacy.exists()


class TestAttribution:
    def test_on_by_default(self, prefs_store):
        assert prefs.attribution_enabled() is True

    def test_round_trip(self, prefs_store):
        prefs.set_attribution_enabled(False)
        assert prefs.attribution_enabled() is False
        assert stored(prefs_store)["attribution"] is False


class TestLabel:
    def test_unlimited(self, prefs_store):
        assert prefs.history_label(0) == "unlimited"

    def test_formatted(self, prefs_store):
        assert prefs.history_label(5000) == "5,000 rows"


class TestAmbiguousWidthCache:
    """The remembered terminal measurement: ask once, not on every start."""

    def test_unknown_terminal_has_no_answer(self, prefs_store):
        assert prefs.ambiguous_width("xterm") is None

    def test_round_trips_a_measurement(self, prefs_store):
        prefs.set_ambiguous_width("xterm-kitty", 2)
        assert prefs.ambiguous_width("xterm-kitty") == 2

    def test_a_silent_terminal_is_remembered_as_zero(self, prefs_store):
        prefs.set_ambiguous_width("dumb", 0)
        assert prefs.ambiguous_width("dumb") == 0

    def test_a_stale_answer_is_asked_again(self, prefs_store):
        prefs.set_ambiguous_width("xterm", 2)
        data = stored(prefs_store)
        data["ambiguous_width"]["xterm"]["checked"] -= prefs.AMBIGUOUS_TTL_SECONDS + 1
        seed(prefs_store, data)
        assert prefs.ambiguous_width("xterm") is None

    def test_nonsense_entries_are_ignored(self, prefs_store):
        for bad in ("2", {"cells": 7, "checked": 1}, {"cells": True, "checked": 9}, 3):
            seed(prefs_store, {"ambiguous_width": {"xterm": bad}})
            assert prefs.ambiguous_width("xterm") is None

    def test_keeps_the_newest_terminals_only(self, prefs_store):
        for index in range(prefs.AMBIGUOUS_CACHE_LIMIT + 4):
            prefs.set_ambiguous_width(f"term-{index}", 1)
        data = stored(prefs_store)["ambiguous_width"]
        assert len(data) == prefs.AMBIGUOUS_CACHE_LIMIT
        assert "term-0" not in data
        assert f"term-{prefs.AMBIGUOUS_CACHE_LIMIT + 3}" in data

    def test_forget_clears_every_answer(self, prefs_store):
        prefs.set_ambiguous_width("xterm", 2)
        prefs.forget_ambiguous_widths()
        assert prefs.ambiguous_width("xterm") is None


class TestTerminalIdentity:
    def test_term_alone(self):
        assert prefs.terminal_identity({"TERM": "xterm-256color", "LANG": "C"}) == (
            "xterm-256color c"
        )

    def test_program_and_version_are_part_of_the_name(self):
        ident = prefs.terminal_identity(
            {
                "TERM": "xterm-256color",
                "TERM_PROGRAM": "iTerm.app",
                "TERM_PROGRAM_VERSION": "3.5.0",
                "LANG": "en_US.UTF-8",
            }
        )
        assert ident == "xterm-256color iTerm.app/3.5.0 en"

    def test_the_locale_is_part_of_the_name(self):
        # Several terminals pick ambiguous=double from the C locale, so the same
        # window can need a different answer after a language change.
        base = {"TERM": "xterm", "LANG": "en_US.UTF-8"}
        japanese = {"TERM": "xterm", "LANG": "ja_JP.UTF-8"}
        assert prefs.terminal_identity(base) != prefs.terminal_identity(japanese)

    def test_missing_environment_still_names_something(self):
        assert prefs.terminal_identity({}) == "unknown c"
