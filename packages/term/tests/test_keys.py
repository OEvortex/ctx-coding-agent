"""Key decoding: the sequences a terminal sends for the keys vx binds."""

from typing import ClassVar

import ctx.term.keys as keys
import ctx.term.mouse as mouse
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


def kitty(*seqs: bytes) -> list[keys.KeyEvent]:
    decoder = KeyDecoder(structured=True, kitty=True)
    out: list[keys.KeyEvent] = []
    for seq in seqs:
        out.extend(decoder.feed(seq))
    return out


def kitty_strings(*seqs: bytes) -> list[str]:
    decoder = KeyDecoder(kitty=True)
    out: list[str] = []
    for seq in seqs:
        out.extend(decoder.feed(seq))
    return out


class TestKittyProtocol:
    """The protocol's ``CSI key[:shifted];mods[:event];text u`` form."""

    def test_shift_enter(self):
        assert kitty(b"\x1b[13;2u") == [keys.KeyEvent("enter", frozenset({"shift"}))]

    def test_ctrl_enter(self):
        assert kitty(b"\x1b[13;5u") == [keys.KeyEvent("enter", frozenset({"ctrl"}))]

    def test_shifted_letter_keeps_its_modifier_and_carries_the_text(self):
        (event,) = kitty(b"\x1b[97:65;2;65u")
        assert event == keys.KeyEvent("a", frozenset({"shift"}), "text", "A")
        assert event.chord == "shift+a"

    def test_plain_letter_with_text(self):
        (event,) = kitty(b"\x1b[97;1;97u")
        assert event == keys.KeyEvent("a", frozenset(), "text", "a")

    def test_shifted_digit_reports_the_symbol_it_types(self):
        (event,) = kitty(b"\x1b[49:33;2;33u")
        assert (event.name, event.mods, event.text) == ("1", frozenset({"shift"}), "!")
        assert event.chord == "shift+1"

    def test_control_chord_inserts_nothing(self):
        (event,) = kitty(b"\x1b[105;5u")
        assert event == keys.KeyEvent("i", frozenset({"ctrl"}))
        assert event.text is None

    def test_ctrl_bracket_is_its_own_key_now(self):
        # ``ESC [`` is a CSI opener in a legacy stream; the protocol names it.
        (event,) = kitty(b"\x1b[91;5u")
        assert event == keys.KeyEvent("[", frozenset({"ctrl"}))

    def test_shift_letter_survives_a_split_read(self):
        assert kitty(b"\x1b[97:65;2", b";65u") == [
            keys.KeyEvent("a", frozenset({"shift"}), "text", "A")
        ]

    def test_release_and_repeat_event_types(self):
        assert kitty(b"\x1b[97;1:3u")[0].event == "release"
        assert kitty(b"\x1b[97;1:2u")[0].event == "repeat"
        assert kitty(b"\x1b[97;1:1u")[0].event == "press"
        assert kitty(b"\x1b[97;1u")[0].event == "press"

    def test_release_names_the_same_chord_as_its_press(self):
        press, release = kitty(b"\x1b[13;5u", b"\x1b[13;5:3u")
        assert press.chord == release.chord == "ctrl+enter"

    def test_f13_is_a_named_key(self):
        assert kitty(b"\x1b[57376u") == [keys.KeyEvent("f13")]
        assert kitty(b"\x1b[57376;2u") == [keys.KeyEvent("f13", frozenset({"shift"}))]

    def test_functional_key_with_an_event_type(self):
        # kitty keeps the legacy shape for functional keys, with the event
        # type as a sub-field of the modifier.
        (event,) = kitty(b"\x1b[1;5:3A")
        assert event == keys.KeyEvent("up", frozenset({"ctrl"}), "key", None, "release")

    def test_kitty_tilde_codes_the_legacy_tables_do_not_have(self):
        assert kitty(b"\x1b[13;2:1~") == [keys.KeyEvent("f3", frozenset({"shift"}))]
        assert kitty(b"\x1b[7;1:1~") == [keys.KeyEvent("home")]

    def test_shift_tab_in_either_spelling(self):
        assert kitty(b"\x1b[9;2u") == [keys.KeyEvent("tab", frozenset({"shift"}))]
        assert kitty(b"\x1b[1;2:1Z") == [keys.KeyEvent("tab", frozenset({"shift"}))]

    def test_a_text_input_event_names_the_text(self):
        # No key: the OS gave the terminal text (an IME), so text is the event.
        assert kitty(b"\x1b[0;;229u") == [keys.KeyEvent("\u00e5", frozenset(), "text", "\u00e5")]

    def test_alt_wrapped_kitty_event(self):
        (event,) = kitty(b"\x1b\x1b[97;5u")
        assert event == keys.KeyEvent("a", frozenset({"ctrl", "alt"}))

    def test_a_serial_field_degrades_to_unknown(self):
        # Serials are only sent when requested; a field we do not know must not
        # be guessed at.
        assert kitty(b"\x1b[97;1;97;4714u") == [
            keys.KeyEvent("csi:97;1;97;4714u", frozenset(), "unknown")
        ]

    def test_unmapped_private_use_key_degrades(self):
        # LEFT_SHIFT and friends are reported once events are on; the toolkit
        # has no name for them.
        assert kitty(b"\x1b[57441u") == [keys.KeyEvent("csi:57441u", frozenset(), "unknown")]

    def test_malformed_sequences_recover(self):
        assert kitty(b"\x1b[u")[0].kind == "unknown"
        # The matcher hands a bad CSI back with no parameters at all; that
        # must be an unknown event, not an exception.
        events = kitty(b"\x1b[\x07", b"a")
        assert [e.kind for e in events] == ["unknown", "text"]
        events = kitty(b"\x1b[9999999999u", b"a")  # no such code point
        assert [e.kind for e in events] == ["unknown", "text"]
        assert events[1].text == "a"

    def test_protocol_off_leaves_the_sequence_unknown(self):
        assert decode(b"\x1b[13;2u") == ["csi:13;2u"]
        assert structured(b"\x1b[13;2u") == [keys.KeyEvent("csi:13;2u", frozenset(), "unknown")]

    def test_unstructured_strings(self):
        # Legacy hosts keep working: presses look like legacy spellings and a
        # release is marked so a host can still debounce.
        assert kitty_strings(b"\x1b[13;2u", b"\x1b[97:65;2;65u", b"\x1b[97;1:3u") == [
            "shift+enter",
            "shift+a",
            "release:a",
        ]

    def test_repeat_reads_as_a_press_for_string_hosts(self):
        assert kitty_strings(b"\x1b[97;1:2u") == ["a"]


class TestKittyModeFromTheProcessFlag:
    """``set_keyboard_protocol`` is the switch the Terminal maintains."""

    @pytest.fixture(autouse=True)
    def protocol(self):
        keys.set_keyboard_protocol(False)
        yield
        keys.set_keyboard_protocol(False)

    def test_decoder_follows_the_module_flag(self):
        assert keys.keyboard_protocol() is False
        assert structured(b"\x1b[13;2u")[0].kind == "unknown"
        keys.set_keyboard_protocol(True)
        assert keys.keyboard_protocol() is True
        assert structured(b"\x1b[13;2u") == [keys.KeyEvent("enter", frozenset({"shift"}))]

    def test_an_explicit_argument_beats_the_flag(self):
        keys.set_keyboard_protocol(True)
        decoder = KeyDecoder(structured=True, kitty=False)
        assert decoder.feed(b"\x1b[13;2u")[0].kind == "unknown"


class TestLegacyCorpus:
    """A capture of the legacy decoder, so a regression is a red test.

    Every sequence here is what the pre-protocol decoder reported; the protocol
    work must not move a single one of them.
    """

    CAPTURE: ClassVar[list[tuple[bytes, list[str]]]] = [
        (b"a", ["a"]),
        (b"A", ["A"]),
        ("é".encode(), ["é"]),
        (b"\r\n", ["enter", "enter"]),
        (b"\t", ["tab"]),
        (b"\x7f\x08", ["backspace", "backspace"]),
        (b"\x03\x04\x1a\x01", ["ctrl+c", "ctrl+d", "ctrl+z", "ctrl+a"]),
        (b"\x1b[A\x1b[B\x1b[C\x1b[D", ["up", "down", "right", "left"]),
        (b"\x1bOA\x1b[H\x1b[F", ["up", "home", "end"]),
        (b"\x1b[2~\x1b[3~\x1b[5~\x1b[6~", ["insert", "delete", "pageup", "pagedown"]),
        (b"\x1b[Z", ["shift+tab"]),
        (b"\x1b[1;5D\x1b[1;2C", ["ctrl+left", "shift+right"]),
        (b"\x1b[5;5~\x1b[6;2~", ["ctrl+pageup", "shift+pagedown"]),
        (b"\x1bOP\x1bOQ\x1bOR\x1bOS", ["f1", "f2", "f3", "f4"]),
        (
            b"\x1b[15~\x1b[17~\x1b[18~\x1b[19~\x1b[20~\x1b[21~\x1b[23~\x1b[24~",
            ["f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12"],
        ),
        (b"\x1b[15;2~\x1b[15;5~", ["shift+f5", "ctrl+f5"]),
        (b"\x1bI", ["alt+I"]),
        (b"\x1b\x1b[5~", ["alt+pageup"]),
        (b"\x1b[I", ["focus:in"]),
        (b"\x1b[O", ["focus:out"]),
        (b"\x1b[1;2Z", ["csi:1;2Z"]),
        (b"\x1b[<64;10;5M", ["mouse:wheelup:10:5"]),
        (b"\x1b[<0;3;4M\x1b[<0;3;4m", ["mouse:left:3:4", "mouse:release:3:4"]),
        (b"\x1b[200~a\x1b[Zb\x1b[201~", ["paste:a\x1b[Zb"]),
        (b"\x1b[13;2u", ["csi:13;2u"]),
        (b"\x1b[97;5u", ["csi:97;5u"]),
        # Without the protocol, kitty's event sub-field is not a parameter:
        # the CSI stops at the colon and the rest is typed text.
        (b"\x1b[1;5:3A", ["csi:", "3", "A"]),
        (b"\x1b[<0;3;4;7M", ["csi:<0;3;4;7M"]),
        (b"\x1b[5\x07a", ["csi:", "a"]),
    ]

    def test_legacy_events_are_unchanged(self):
        for data, expected in self.CAPTURE:
            assert decode(data) == expected, data


class TestAltSplitReads:
    def test_alt_multibyte_character_split_across_reads(self, clock):
        encoded = "é".encode()
        assert feed_all(b"\x1b" + encoded[:1], encoded[1:]) == ["alt+é"]

    def test_truncated_alt_character_expires_to_replacement(self, clock):
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1b\xc3") == []
        clock[0] += keys._GRACE + 0.01
        assert decoder.flush() == ["alt+\ufffd"]


class TestMouseProtocols:
    """One logical mouse event from every wire format the terminals send."""

    def test_all_encodings_produce_the_same_press_and_release(self):
        sgr_press = b"\x1b[<0;10;5M"
        sgr_release = b"\x1b[<0;10;5m"
        urxvt_press = b"\x1b[0;10;5M"
        urxvt_release = b"\x1b[0;10;5m"
        x10_press = b"\x1b[M" + bytes((32, 42, 37))
        x10_release = b"\x1b[M" + bytes((35, 42, 37))
        for data, expected in (
            (sgr_press, "mouse:left:10:5"),
            (urxvt_press, "mouse:left:10:5"),
            (x10_press, "mouse:left:10:5"),
        ):
            assert decode(data) == [expected], data
        for data in (sgr_release, urxvt_release, x10_release):
            assert decode(data) == ["mouse:release:10:5"], data

    def test_detail_events_across_sgr_and_urxvt(self):
        for prefix in ("<", ""):
            assert decode(f"\x1b[{prefix}32;11;5M".encode()) == ["mouse:move:11:5"]
            assert decode(f"\x1b[{prefix}35;12;5M".encode()) == ["mouse:hover:12:5"]
            assert decode(f"\x1b[{prefix}64;10;5M".encode()) == ["mouse:wheelup:10:5"]
            assert decode(f"\x1b[{prefix}65;10;5M".encode()) == ["mouse:wheeldown:10:5"]
            assert decode(f"\x1b[{prefix}66;10;5M".encode()) == ["mouse:wheelleft:10:5"]
            assert decode(f"\x1b[{prefix}67;10;5M".encode()) == ["mouse:wheelright:10:5"]

    def test_modifier_bits_compose_in_chord_order(self):
        assert decode(b"\x1b[<4;10;5M") == ["mouse:shift+left:10:5"]
        assert decode(b"\x1b[<8;10;5M") == ["mouse:alt+left:10:5"]
        assert decode(b"\x1b[<16;10;5M") == ["mouse:ctrl+left:10:5"]
        assert decode(b"\x1b[<20;10;5M") == ["mouse:shift+ctrl+left:10:5"]
        assert decode(b"\x1b[<28;10;5M") == ["mouse:shift+alt+ctrl+left:10:5"]
        assert decode(b"\x1b[<69;10;5M") == ["mouse:shift+wheeldown:10:5"]

    def test_side_buttons_are_reported(self):
        assert decode(b"\x1b[<128;10;5M") == ["mouse:back:10:5"]
        assert decode(b"\x1b[<129;10;5M") == ["mouse:forward:10:5"]

    def test_x10_hover_and_motion(self):
        hover = b"\x1b[M" + bytes((32 + 35, 32 + 12, 32 + 6))
        assert decode(hover) == ["mouse:hover:12:6"]

    def test_split_reads_across_every_encoding(self, clock):
        assert feed_all(b"\x1b[<0;", b"10;", b"5M") == ["mouse:left:10:5"]
        assert feed_all(b"\x1b[", b"0;10;5", b"M") == ["mouse:left:10:5"]
        x10 = b"\x1b[M" + bytes((32, 42, 37))
        assert feed_all(x10[:2], x10[2:4], x10[4:5], x10[5:]) == ["mouse:left:10:5"]

    def test_malformed_x10_does_not_desync(self):
        out = decode(b"\x1b[M\x00\x00\x00")
        assert out and all(isinstance(event, str) for event in out)

    def test_click_chain_counts_double_and_triple(self, clock):
        decoder = KeyDecoder()
        assert decoder.feed(b"\x1b[<0;10;5M") == ["mouse:left:10:5"]
        assert decoder.feed(b"\x1b[<0;10;5m") == ["mouse:release:10:5"]
        clock[0] += 0.1
        assert decoder.feed(b"\x1b[<0;10;5M") == ["mouse:double-left:10:5"]
        assert decoder.feed(b"\x1b[<0;10;5m") == ["mouse:release:10:5"]
        clock[0] += 0.1
        assert decoder.feed(b"\x1b[<0;10;5M") == ["mouse:triple-left:10:5"]

    def test_click_chain_resets_after_the_interval_or_movement(self, clock):
        decoder = KeyDecoder()
        decoder.feed(b"\x1b[<0;10;5M")
        clock[0] += mouse.CLICK_INTERVAL + 0.01
        assert decoder.feed(b"\x1b[<0;10;5M") == ["mouse:left:10:5"]
        clock[0] += 0.1
        assert decoder.feed(b"\x1b[<0;20;5M") == ["mouse:left:20:5"]

    def test_parse_mouse_exposes_modifiers_and_click_chain(self):
        event = mouse.parse_mouse("mouse:shift+ctrl+double-left:10:5")
        assert event is not None
        assert event.action == "left"
        assert event.modifiers == frozenset({"shift", "ctrl"})
        assert event.clicks == 2
        assert (event.col, event.row) == (9, 4)
        assert event.name == "mouse:shift+ctrl+double-left:10:5"
        assert mouse.parse_mouse("mouse:nope:1:1") is None
        assert mouse.parse_mouse("not-a-mouse") is None

    def test_pixel_coordinates_convert_back_to_cells(self):
        try:
            mouse.set_mouse_cell_size((10, 20))
            assert decode(b"\x1b[<0;101;41M") == ["mouse:left:11:3"]
        finally:
            mouse.set_mouse_cell_size(None)
        assert decode(b"\x1b[<0;101;41M") == ["mouse:left:101:41"]
