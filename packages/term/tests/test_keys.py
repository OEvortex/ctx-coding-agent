"""Key decoding: the sequences a terminal sends for the keys vx binds."""

import ctx.term.keys as keys
import pytest
from ctx.term.keys import KeyDecoder


def decode(*seqs: bytes) -> list[str]:
    decoder = KeyDecoder()
    out: list[str] = []
    for seq in seqs:
        out.extend(decoder.feed(seq))
    return out


class TestPageKeys:
    def test_bare_page_keys(self):
        assert decode(b"\x1b[5~") == ["pageup"]
        assert decode(b"\x1b[6~") == ["pagedown"]

    def test_explicit_no_modifier_parameter(self):
        # Some terminals spell PageUp as CSI 5;1~ rather than CSI 5~.
        assert decode(b"\x1b[5;1~") == ["pageup"]
        assert decode(b"\x1b[6;1~") == ["pagedown"]

    def test_modified_page_keys(self):
        assert decode(b"\x1b[5;2~") == ["shift+pageup"]
        assert decode(b"\x1b[5;5~") == ["ctrl+pageup"]
        assert decode(b"\x1b[6;5~") == ["ctrl+pagedown"]

    def test_split_sequence_is_buffered(self):
        assert decode(b"\x1b[5", b"~") == ["pageup"]


@pytest.fixture
def clock(monkeypatch):
    """A controllable monotonic clock for the decoder's grace period."""
    now = [1000.0]
    monkeypatch.setattr(keys, "monotonic", lambda: now[0])
    return now


def feed_all(*seqs: bytes) -> list[str]:
    decoder = KeyDecoder()
    out: list[str] = []
    for seq in seqs:
        out.extend(decoder.feed(seq))
    return out


class TestSplitEscape:
    def test_csi_split_after_esc_has_no_phantom(self, clock):
        # ESC arrives at the end of one read; the rest of the CSI in the next.
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1b") == []
        assert decoder.feed(b"[5~") == ["pageup"]

    def test_every_byte_of_a_csi_can_arrive_separately(self, clock):
        assert feed_all(b"\x1b", b"[", b"1", b";", b"5", b"D") == ["ctrl+left"]

    def test_ss3_split_after_esc(self, clock):
        assert feed_all(b"\x1b", b"O", b"A") == ["up"]

    def test_lone_escape_emitted_after_grace(self, clock):
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1b") == []
        assert decoder.flush() == []  # still inside the grace period
        clock[0] += keys._GRACE + 0.01
        assert decoder.flush() == ["esc"]

    def test_escape_followed_by_key_after_grace(self, clock):
        decoder = KeyDecoder()
        decoder.feed(b"\x1b")
        clock[0] += keys._GRACE + 0.01
        assert decoder.feed(b"a") == ["esc", "a"]

    def test_escape_then_key_within_grace_is_alt(self, clock):
        # ESC + char inside the grace window is indistinguishable from Alt+key.
        assert feed_all(b"\x1b", b"a") == ["alt+a"]

    def test_double_escape_collapses_to_pending(self, clock):
        # ESC ESC: the second ESC stays pending; one "esc" after the grace.
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1b\x1b") == []
        clock[0] += keys._GRACE + 0.01
        assert decoder.flush() == ["esc"]

    def test_esc_prefixed_sequence_is_alt_key(self, clock):
        # rxvt Meta+key: ESC + the normal sequence, e.g. Meta+PageUp.
        assert decode(b"\x1b\x1b[5~") == ["alt+pageup"]
        assert decode(b"\x1b\x1bOA") == ["alt+up"]


class TestSplitUtf8:
    def test_two_byte_char_split(self, clock):
        assert feed_all("é".encode()[:1], "é".encode()[1:]) == ["é"]

    def test_three_byte_char_split(self, clock):
        euro = "€".encode()
        assert feed_all(euro[:2], euro[2:]) == ["€"]

    def test_four_byte_char_split(self, clock):
        emoji = "\U0001f600".encode()
        assert feed_all(emoji[:1], emoji[1:3], emoji[3:]) == ["\U0001f600"]

    def test_truncated_char_expires_to_replacement(self, clock):
        decoder = KeyDecoder()
        assert decoder.feed("€".encode()[:2]) == []
        clock[0] += keys._GRACE + 0.01
        assert decoder.flush() == ["\ufffd"]

    def test_invalid_utf8_still_replacement(self):
        assert decode(b"\xff") == ["\ufffd"]
        assert decode(b"\xc3x") == ["\ufffd", "x"]


class TestModifiedSequences:
    def test_modified_csi_split(self, clock):
        assert feed_all(b"\x1b[1;", b"5D") == ["ctrl+left"]

    def test_parameterised_ss3(self, clock):
        # Some terminals spell modified arrows as ESC O <params> <final>.
        assert decode(b"\x1bO1;5D") == ["ctrl+left"]
        assert feed_all(b"\x1bO1;", b"5D") == ["ctrl+left"]
        assert decode(b"\x1bO5;5~") == ["ctrl+pageup"]
        assert decode(b"\x1bO5~") == ["pageup"]

    def test_parameterised_ss3_waits_for_final(self, clock):
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1bO1;") == []
        assert decoder.feed(b"5D") == ["ctrl+left"]

    def test_modifier_on_already_modified_key_not_stacked(self, clock):
        # CSI 1;2Z would otherwise become "shift+shift+tab".
        assert decode(b"\x1b[1;2Z") == ["csi:1;2Z"]


def structured(*seqs: bytes) -> list[keys.KeyEvent]:
    decoder = KeyDecoder(structured=True)
    out: list[keys.KeyEvent] = []
    for seq in seqs:
        out.extend(decoder.feed(seq))
    return out


class TestStructuredText:
    def test_plain_character(self):
        (event,) = structured(b"x")
        assert event == keys.KeyEvent("x", frozenset(), "text", "x")

    def test_uppercase_is_the_shifted_character(self):
        # A legacy terminal sends no shift report for a letter: it sends "A".
        (event,) = structured(b"A")
        assert event == keys.KeyEvent("A", frozenset(), "text", "A")
        assert event.chord == "A"

    def test_wide_character(self):
        (event,) = structured("€".encode())
        assert (event.name, event.kind, event.text) == ("€", "text", "€")

    def test_alt_character_keeps_the_text(self):
        (event,) = structured(b"\x1bq")
        assert event == keys.KeyEvent("q", frozenset({"alt"}), "text", "q")
        assert event.chord == "alt+q"

    def test_space_is_named_in_its_chord(self):
        (event,) = structured(b" ")
        assert event.text == " "
        assert event.chord == "space"


class TestStructuredKeys:
    def test_control_keys(self):
        assert structured(b"\r") == [keys.KeyEvent("enter")]
        assert structured(b"\t") == [keys.KeyEvent("tab")]
        assert structured(b"\x7f") == [keys.KeyEvent("backspace")]

    def test_enter_and_its_aliases_are_one_key(self):
        # CR, LF, ctrl+j and ctrl+m all arrive as the same byte pair.
        assert structured(b"\n") == structured(b"\r") == [keys.KeyEvent("enter")]

    def test_escape_after_the_grace_window(self, clock):
        decoder = KeyDecoder(structured=True)
        assert decoder.feed(b"\x1b") == []
        clock[0] += keys._GRACE + 0.01
        assert decoder.flush() == [keys.KeyEvent("esc")]

    def test_arrows(self):
        assert [e.name for e in structured(b"\x1b[A\x1b[B\x1b[C\x1b[D")] == [
            "up",
            "down",
            "right",
            "left",
        ]

    def test_home_end_page_and_edit_keys(self):
        families = structured(b"\x1b[H\x1b[F\x1b[5~\x1b[6~\x1b[2~\x1b[3~")
        assert [e.name for e in families] == [
            "home",
            "end",
            "pageup",
            "pagedown",
            "insert",
            "delete",
        ]

    def test_function_keys(self):
        ss3 = structured(b"\x1bOP\x1bOQ\x1bOR\x1bOS")
        tilde = structured(b"\x1b[15~\x1b[17~\x1b[18~\x1b[19~")
        more = structured(b"\x1b[20~\x1b[21~\x1b[23~\x1b[24~")
        assert [e.name for e in ss3 + tilde + more] == [f"f{n}" for n in range(1, 13)]

    def test_function_key_with_modifier(self):
        (event,) = structured(b"\x1b[15;2~")
        assert event == keys.KeyEvent("f5", frozenset({"shift"}))
        assert event.chord == "shift+f5"

    def test_ctrl_character_has_no_text(self):
        (event,) = structured(b"\x12")
        assert event == keys.KeyEvent("r", frozenset({"ctrl"}), "key", None)
        assert event.text is None

    def test_shift_tab(self):
        (event,) = structured(b"\x1b[Z")
        assert event.mods == frozenset({"shift"})
        assert event.name == "tab"

    def test_alt_control_character(self):
        (event,) = structured(b"\x1b\x01")
        assert event == keys.KeyEvent("a", frozenset({"alt", "ctrl"}), "key")
        assert event.chord == "ctrl+alt+a"


class TestStructuredFocus:
    def test_focus_in(self):
        assert structured(b"\x1b[I") == [keys.KeyEvent("in", frozenset(), "focus")]

    def test_focus_out(self):
        assert structured(b"\x1b[O") == [keys.KeyEvent("out", frozenset(), "focus")]

    def test_focus_does_not_take_modifiers(self):
        # A parameterised form is not a focus report; it stays unknown.
        (event,) = structured(b"\x1b[1;2I")
        assert event.kind == "unknown"

    def test_focus_has_no_chord(self):
        assert keys.to_event("focus:out").chord is None


class TestStructuredPaste:
    def test_paste_is_one_event(self):
        (event,) = structured(b"\x1b[200~hello\x1b[201~")
        assert event == keys.KeyEvent("paste", frozenset(), "paste", "hello")

    def test_paste_keeps_embedded_escape_sequences(self):
        decoder = KeyDecoder(structured=True)
        events = decoder.feed(b"\x1b[200~a\x1b[Zb\x1b[201~tail")
        # One paste event for the payload, then ordinary decoding resumes.
        assert events[0] == keys.KeyEvent("paste", frozenset(), "paste", "a\x1b[Zb")
        assert [e.text for e in events[1:]] == list("tail")

    def test_paste_survives_split_reads(self):
        assert structured(b"\x1b[200~ab", b"cd\x1b[201~") == [
            keys.KeyEvent("paste", frozenset(), "paste", "abcd")
        ]


class TestStructuredDegradation:
    def test_unknown_sequence_keeps_the_legacy_name(self):
        (event,) = structured(b"\x1b[1;2Z")
        assert event == keys.KeyEvent("csi:1;2Z", frozenset(), "unknown")
        assert event.chord is None

    def test_mouse_report_passes_through(self):
        (event,) = structured(b"\x1b[<64;10;5M")
        assert (event.kind, event.name) == ("mouse", "mouse:wheelup:10:5")
        assert event.chord is None

    def test_split_sequence(self):
        assert structured(b"\x1b[1;", b"5D") == [keys.KeyEvent("left", frozenset({"ctrl"}))]

    def test_malformed_csi_recovers_without_desync(self):
        # BEL cannot appear inside a CSI; the bad prefix is dropped and the
        # following "a" still decodes.
        events = structured(b"\x1b[5\x07a")
        assert [e.kind for e in events] == ["unknown", "text"]
        assert events[1].text == "a"

    def test_unstructured_returns_the_same_strings_as_before(self):
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1b[I") == ["focus:in"]
        assert decoder.feed(b"\x1bOP") == ["f1"]

    def test_pending_exposes_held_bytes(self, clock):
        decoder = KeyDecoder()
        decoder.feed(b"\x1b[1;")
        assert decoder.pending == b"\x1b[1;"


class TestChordEncoding:
    def test_round_trips_through_the_decoder(self):
        for chord in ("ctrl+r", "alt+enter", "f5", "shift+tab", "ctrl+alt+left", "A"):
            (event,) = structured(keys.bytes_for_chord(chord))
            assert keys.canonical(chord) == event.chord

    def test_escape_round_trip_needs_the_grace_window(self, clock):
        decoder = KeyDecoder(structured=True)
        data = keys.bytes_for_chord("esc")
        assert decoder.feed(data) == []
        clock[0] += keys._GRACE + 0.01
        assert [e.name for e in decoder.flush()] == ["esc"]

    def test_aliases_normalise_to_the_decoder_names(self):
        assert keys.canonical("PgUp") == "pageup"
        assert keys.canonical("return") == "enter"
        assert keys.canonical("Escape") == "esc"
        assert keys.canonical("F5") == "f5"

    def test_indistinguishable_chords_collapse(self):
        # What the terminal really sends, not what was written.
        assert keys.canonical("shift+a") == "A"
        assert keys.canonical("ctrl+shift+a") == "ctrl+a"
        assert keys.canonical("ctrl+i") == "tab"
        assert keys.canonical("ctrl+m") == "enter"
        assert keys.canonical("ctrl+h") == "backspace"

    def test_unencodable_chords_raise(self):
        for chord in ("shift+enter", "ctrl+enter", "shift+1", "alt+esc", "f13"):
            with pytest.raises(ValueError):
                keys.parse_chord(chord)

    def test_a_chord_needs_a_key_after_its_modifiers(self):
        with pytest.raises(ValueError):
            keys.parse_chord("ctrl+")
