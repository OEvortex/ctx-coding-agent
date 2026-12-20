"""The chord registry: normalisation, lookup against real bytes, help rows."""

import ctx.term.keys as keys
import pytest
from ctx.term import ansi
from ctx.term.keys import Bindings, KeyDecoder


class Clock:
    """Advance the decoder's grace-period clock without waiting."""

    def __init__(self, monkeypatch):
        self.now = [1000.0]
        monkeypatch.setattr(keys, "monotonic", lambda: self.now[0])

    def tick(self) -> None:
        self.now[0] += keys._GRACE + 0.01


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def registry() -> Bindings:
    return (
        Bindings()
        .on("ctrl+r", "search history")
        .on("ctrl+s", "save")
        .on("ctrl+shift+a", "select all")
        .on("A", "insert a")
        .on("alt+enter", "newline")
        .on("f5", "refresh")
        .on("ctrl+alt+left", "previous word")
        .on("escape", "cancel")
    )


class TestRegistration:
    def test_on_returns_the_registry_for_chaining(self):
        b = Bindings()
        assert b.on("ctrl+r", "search") is b

    def test_registration_order_is_kept(self):
        assert registry().chords() == [
            "ctrl+r",
            "ctrl+s",
            "ctrl+a",
            "A",
            "alt+enter",
            "f5",
            "ctrl+alt+left",
            "esc",
        ]

    def test_duplicate_keeps_its_place_and_takes_the_new_description(self):
        b = Bindings().on("ctrl+r", "search history").on("ctrl+s", "save")
        b.on("ctrl+r", "search again")
        assert b.chords() == ["ctrl+r", "ctrl+s"]
        assert b.lookup("ctrl+r") == "search again"

    def test_duplicate_without_a_description_keeps_the_first(self):
        b = Bindings().on("ctrl+r", "search history").on("ctrl+r")
        assert b.lookup("ctrl+r") == "search history"

    def test_unencodable_chord_is_refused(self):
        # No legacy terminal can send these apart from their base keys.
        with pytest.raises(ValueError):
            Bindings().on("shift+enter", "newline")

    def test_unknown_key_name_is_refused(self):
        with pytest.raises(ValueError):
            Bindings().on("f13")


class TestLookup:
    def test_lookup_by_legacy_string(self):
        assert registry().lookup("ctrl+r") == "search history"
        assert registry().lookup("ctrl+left") is None

    def test_lookup_by_event(self):
        b = registry()
        assert b.lookup(keys.KeyEvent("left", frozenset({"ctrl", "alt"}))) == "previous word"

    def test_written_chords_reach_the_row_their_bytes_report(self):
        # "ctrl+shift+a" is registered as "ctrl+a": a terminal sends one ctrl
        # byte for it, so the decoder reports that same row.
        b = registry()
        assert b.lookup(keys.to_event("ctrl+a")) == "select all"
        assert keys.canonical("ctrl+shift+a") == "ctrl+a"
        assert keys.canonical("shift+a") == "A"
        assert b.lookup(keys.to_event("A")) == "insert a"

    def test_a_chord_string_is_not_mistaken_for_a_legacy_event(self):
        # lookup takes what the decoder reports, not a written chord: the
        # written spelling carries modifiers the terminal never sent.
        b = registry()
        assert b.lookup("ctrl+shift+a") is None

    def test_non_keyboard_events_do_not_match(self):
        b = registry()
        assert b.lookup(keys.KeyEvent("paste", frozenset(), "paste", "x")) is None
        assert b.lookup(keys.KeyEvent("in", frozenset(), "focus")) is None

    def test_missing_chord_is_none(self):
        assert Bindings().lookup("ctrl+r") is None


class TestDecoderRoundTrip:
    """The invariant that keeps the registry and the decoder honest.

    Every chord the cheat sheet prints must be what actually comes out of the
    decoder when the terminal sends that chord's bytes.
    """

    def decode(self, chord: str, clock: Clock) -> keys.KeyEvent:
        decoder = KeyDecoder(structured=True)
        events = decoder.feed(keys.bytes_for_chord(chord))
        if not events:
            clock.tick()
            events = decoder.flush()
        assert len(events) == 1
        return events[0]

    def test_every_chord_is_reported_by_the_decoder(self, clock):
        b = registry()
        for chord in b.chords():
            event = self.decode(chord, clock)
            assert event.chord == chord
            assert b.lookup(event) == b.lookup(event.chord)

    def test_help_rows_print_chords_the_decoder_reports(self, clock):
        b = registry()
        for chord, row in zip(b.chords(), b.help_rows(60), strict=True):
            assert chord in ansi.strip_ansi(row)
            event = self.decode(chord, clock)
            assert b.lookup(event) is not None

    def test_legacy_string_events_match_structured_ones(self, clock):
        b = Bindings().on("ctrl+alt+left", "previous word")
        assert b.lookup("alt+ctrl+left") == "previous word"


class TestHelpRows:
    def test_rows_are_the_chords_in_order(self):
        rows = registry().help_rows(60)
        assert len(rows) == len(registry().chords())
        assert ansi.strip_ansi(rows[0]).startswith("ctrl+r")

    def test_every_row_is_exactly_cols_wide(self):
        b = registry().on("ctrl+shift+pagedown", "jump to the last message, 消息末尾")
        for cols in (20, 40, 80):
            for row in b.help_rows(cols):
                assert ansi.width(row) == cols

    def test_descriptions_are_clipped_not_wrapped(self):
        b = Bindings().on("ctrl+r", "搜索历史记录并重新运行之前输入的任何一条提示")
        (row,) = b.help_rows(40)
        assert ansi.width(row) == 40
        assert "…" in row

    def test_chord_column_is_clipped_before_descriptions(self):
        b = Bindings().on("ctrl+shift+pagedown", "last")
        (row,) = b.help_rows(20)
        assert ansi.width(row) == 20
        assert "ctrl+shift+pagedown" not in row
        assert "…" in row

    def test_narrow_enough_drops_descriptions(self):
        b = Bindings().on("f5", "refresh")
        rows = b.help_rows(3)
        assert rows and all(ansi.width(row) == 3 for row in rows)
        assert "refresh" not in rows[0]

    def test_description_column_is_a_single_column(self):
        b = Bindings().on("f5", "refresh").on("f6", "next")
        first, second = b.help_rows(40)
        assert first.index("refresh") == second.index("next")

    def test_no_rows_without_bindings_or_columns(self):
        assert Bindings().help_rows(40) == []
        assert registry().help_rows(0) == []

    def test_rows_carry_no_escapes_without_colour(self, monkeypatch):
        monkeypatch.setenv("NO_COLOR", "1")
        for row in registry().help_rows(60):
            assert "\x1b" not in row

    def test_chords_are_styled_with_colour(self):
        rows = registry().help_rows(60)
        assert all(row.startswith("\x1b[") for row in rows)
        assert all(ansi.width(row) == 60 for row in rows)


@pytest.fixture(autouse=True)
def protocol_off():
    """The protocol flag is process state; never let a test leak it."""
    keys.set_keyboard_protocol(False)
    yield
    keys.set_keyboard_protocol(False)


def kitty_registry(**kwargs) -> Bindings:
    return (
        Bindings(**kwargs)
        .on("shift+enter", "insert newline")
        .on("ctrl+enter", "submit")
        .on("ctrl+r", "search history")
        .on("shift+1", "select first")
        .on("f13", "nudge")
    )


class TestKittyChords:
    """Chords the legacy encoding cannot express, once the protocol is on."""

    def test_opt_in_registry_accepts_them(self):
        assert kitty_registry(kitty=True).chords() == [
            "shift+enter",
            "ctrl+enter",
            "ctrl+r",
            "shift+1",
            "f13",
        ]

    def test_the_process_flag_is_the_default(self):
        with pytest.raises(ValueError):
            Bindings().on("shift+enter", "newline")
        keys.set_keyboard_protocol(True)
        assert Bindings().on("shift+enter", "newline").chords() == ["shift+enter"]

    def test_they_come_back_from_their_own_bytes(self, clock):
        b = kitty_registry(kitty=True)
        for chord in b.chords():
            decoder = KeyDecoder(structured=True, kitty=True)
            events = decoder.feed(keys.bytes_for_chord(chord, kitty=True))
            assert len(events) == 1, chord
            assert b.lookup(events[0]) is not None, chord

    def test_the_documented_sequences(self):
        assert keys.bytes_for_chord("shift+enter", kitty=True) == b"\x1b[13;2u"
        assert keys.bytes_for_chord("ctrl+enter", kitty=True) == b"\x1b[13;5u"
        assert keys.bytes_for_chord("shift+1", kitty=True) == b"\x1b[49:33;2;33u"
        assert keys.bytes_for_chord("f13", kitty=True) == b"\x1b[57376u"

    def test_nothing_collapses_in_kitty_mode(self):
        assert keys.canonical("shift+a", kitty=True) == "shift+a"
        assert keys.canonical("A", kitty=True) == "shift+a"
        assert keys.canonical("ctrl+shift+a", kitty=True) == "ctrl+shift+a"
        assert keys.canonical("ctrl+i", kitty=True) == "ctrl+i"
        assert keys.canonical("ctrl+[", kitty=True) == "ctrl+["
        assert keys.canonical("alt+esc", kitty=True) == "alt+esc"
        assert keys.canonical("shift+space", kitty=True) == "shift+space"

    def test_a_release_still_finds_its_press_row(self, clock):
        # A host that debounces reads event.event; the row must still resolve.
        b = kitty_registry(kitty=True)
        decoder = KeyDecoder(structured=True, kitty=True)
        (release,) = decoder.feed(b"\x1b[13;2:3u")
        assert release.event == "release"
        assert b.lookup(release) == "insert newline"

    def test_still_impossible_chords_are_refused(self):
        for chord in ("f36", "caps_lock", "super+a", "hyper+a", "ctrl+"):
            with pytest.raises(ValueError):
                keys.parse_chord(chord, kitty=True)

    def test_help_rows_print_kitty_chords_at_the_right_width(self, clock):
        b = kitty_registry(kitty=True)
        for cols in (20, 40, 80):
            rows = b.help_rows(cols)
            assert len(rows) == 5
            for row in rows:
                assert ansi.width(row) == cols


class TestKittyRoundTripInvariant:
    """Accepted means the decoder reports it; refused means nothing can."""

    NAMES = (
        "enter",
        "tab",
        "esc",
        "backspace",
        "insert",
        "delete",
        "up",
        "down",
        "left",
        "right",
        "home",
        "end",
        "pageup",
        "pagedown",
        "space",
        "a",
        "b",
        "1",
        "2",
        "[",
        ",",
        # Names the decoder has no key for: every one of them must be refused.
        "f36",
        "caps_lock",
        "media_play",
        *(f"f{n}" for n in range(1, 36)),
    )

    MODS = ((), ("shift",), ("ctrl",), ("alt",), ("shift", "ctrl"), ("shift", "alt"))

    def candidates(self):
        for name in self.NAMES:
            for mods in self.MODS:
                yield "+".join([*mods, name])

    def test_every_candidate_is_accepted_with_a_round_trip_or_refused(self, clock):
        accepted = refused = 0
        for chord in self.candidates():
            try:
                event = keys.parse_chord(chord, kitty=True)
            except ValueError:
                refused += 1
                with pytest.raises(ValueError):
                    keys.bytes_for_chord(chord, kitty=True)
                with pytest.raises(ValueError):
                    Bindings(kitty=True).on(chord)
                continue
            accepted += 1
            decoder = KeyDecoder(structured=True, kitty=True)
            events = decoder.feed(keys.bytes_for_chord(chord, kitty=True))
            assert len(events) == 1, chord
            assert events[0].chord == event.chord, chord
            assert events[0].chord == keys.canonical(chord, kitty=True), chord
        assert accepted > 200 and refused > 0

    def test_the_legacy_registry_is_unchanged_by_the_kitty_one(self):
        # Same written chord, both modes: the legacy answer still collapses.
        assert keys.canonical("ctrl+shift+a") == "ctrl+a"
        assert keys.canonical("ctrl+shift+a", kitty=True) == "ctrl+shift+a"
        with pytest.raises(ValueError):
            keys.parse_chord("shift+enter")
