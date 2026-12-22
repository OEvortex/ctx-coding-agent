"""The six data modules of the sweep, pinned to the behaviour Monty documents.

Each case runs in a sandbox session and asserts the answer the reference pins in
``crates/monty/test_cases`` and ``docs/limitations``. Where this port answers differently from
Monty, the difference is asserted here on purpose under the comment that names the missing
core hook, so the divergence cannot regress silently.
"""

from __future__ import annotations

import json as host_json

import pytest
from conftest import RunMonty
from pymonty import MontyRuntimeError

# --- json -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("json.loads('{\"a\": [1, 2.5, true, null]}')", {"a": [1, 2.5, True, None]}),
        ("json.loads('-0')", 0),
        ("json.loads('1e400')", float("inf")),
        ("json.loads('\"\\\\ud83d\\\\ude00\"')", "\U0001f600"),
        ("[type(json.loads('1')).__name__, type(json.loads('1.0')).__name__]", ["int", "float"]),
        ("json.dumps({'b': 1, 'a': [True, None]}, sort_keys=True)", '{"a": [true, null], "b": 1}'),
        ("json.dumps('é', ensure_ascii=False)", '"é"'),
        ("json.dumps([1], indent=2)", "[\n  1\n]"),
        ("json.dumps([1, 2], separators=(',', ':'))", "[1,2]"),
    ],
)
def test_json_values(monty_run: RunMonty, code: str, expected: object) -> None:
    assert monty_run("import json\n" + code) == expected


def test_json_rounds_trip_through_the_host_decoder(monty_run: RunMonty) -> None:
    text = monty_run("import json\njson.dumps({'a': [1, 2.5, 'x'], 'b': None})")
    assert host_json.loads(text) == {"a": [1, 2.5, "x"], "b": None}


@pytest.mark.parametrize(
    ("code", "message"),
    [
        (
            "json.loads(\"{'a': 1}\")",
            "Expecting property name enclosed in double quotes: line 1 column 2 (char 1)",
        ),
        (
            "json.loads('[1,]')",
            "Illegal trailing comma before end of array: line 1 column 3 (char 2)",
        ),
        ("json.loads('1\\n2')", "Extra data: line 2 column 1 (char 2)"),
    ],
)
def test_json_decode_messages(monty_run: RunMonty, code: str, message: str) -> None:
    with pytest.raises(MontyRuntimeError) as raised:
        monty_run("import json\n" + code)
    assert str(raised.value).removeprefix("JSONDecodeError: ") == message


def test_json_decode_error_is_a_value_error(monty_run: RunMonty) -> None:
    monty_run(
        "import json\n"
        "try:\n"
        "    json.loads('{')\n"
        "except ValueError as exc:\n"
        "    assert isinstance(exc, json.JSONDecodeError)\n"
        "    assert type(exc).__name__ == 'JSONDecodeError'\n"
    )


def test_json_rejects_a_byte_order_mark_in_str_but_strips_it_from_bytes(
    monty_run: RunMonty,
) -> None:
    with pytest.raises(MontyRuntimeError):
        monty_run("import json\njson.loads('\\ufeff{}')")
    assert monty_run("import json\njson.loads(b'\\xef\\xbb\\xbf{}')") == {}


def test_json_encoder_class_is_gone(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError):
        monty_run("import json\njson.JSONEncoder")


# --- csv --------------------------------------------------------------------


def test_csv_reader_round_trips_quoted_fields(monty_run: RunMonty) -> None:
    assert monty_run("import csv, io\nlist(csv.reader(io.StringIO('a,\"b,c\"\\r\\n')))") == [
        ["a", "b,c"]
    ]


def test_csv_writer_quotes_when_it_must(monty_run: RunMonty) -> None:
    assert (
        monty_run(
            "import csv, io\n"
            "sink = io.StringIO()\n"
            "csv.writer(sink).writerow(['a,b', 'c'])\n"
            "sink.getvalue()"
        )
        == '"a,b",c\r\n'
    )


def test_csv_dict_reader_uses_the_header(monty_run: RunMonty) -> None:
    assert monty_run(
        "import csv, io\n"
        "reader = csv.DictReader(io.StringIO('a,b\\r\\n1,2\\r\\n'))\n"
        "reader.fieldnames, list(reader)"
    ) == (["a", "b"], [{"a": "1", "b": "2"}])


def test_csv_dialect_exposes_its_parameters(monty_run: RunMonty) -> None:
    assert monty_run(
        "import csv\n(csv.excel.delimiter, csv.excel.lineterminator, csv.Dialect.__name__)"
    ) == (",", "\r\n", "Dialect")


def test_csv_error_is_catchable_and_reads_as_error(monty_run: RunMonty) -> None:
    monty_run(
        "import csv\n"
        "try:\n"
        "    csv.get_dialect('nope')\n"
        "except csv.Error as exc:\n"
        "    assert str(exc) == 'unknown dialect'\n"
        "    assert type(exc).__name__ == 'Error'\n"
    )


def test_csv_field_size_limit_is_fixed(monty_run: RunMonty) -> None:
    assert monty_run("import csv\ncsv.field_size_limit()") == 131_072


# --- tomllib ----------------------------------------------------------------


def test_tomllib_reads_the_documented_types(monty_run: RunMonty) -> None:
    document = monty_run(
        "import tomllib\n"
        "text = 'a = 1\\nb = [1.5, true]\\nc = 1979-05-27T07:32:00Z\\n[d]\\ne = \"x\"'\n"
        "parsed = tomllib.loads(text)\n"
        "(parsed['a'], parsed['b'], parsed['c'].year, parsed['d']['e'])"
    )
    assert document == (1, [1.5, True], 1979, "x")


def test_tomllib_signature_is_positional_only(monty_run: RunMonty) -> None:
    with pytest.raises(
        MontyRuntimeError, match="loads\\(\\) got an unexpected keyword argument 's'"
    ):
        monty_run("import tomllib\ntomllib.loads(s='a = 1')")
    with pytest.raises(MontyRuntimeError, match="unexpected keyword argument 'parse_float'"):
        monty_run("import tomllib\ntomllib.loads('a = 1', parse_float=float)")


def test_tomllib_requires_str(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError, match="Expected str object, not 'bytes'"):
        monty_run("import tomllib\ntomllib.loads(b'a = 1')")


def test_tomllib_decode_error_is_a_value_error(monty_run: RunMonty) -> None:
    monty_run(
        "import tomllib\n"
        "try:\n"
        "    tomllib.loads('?')\n"
        "except ValueError as exc:\n"
        "    assert type(exc).__name__ == 'TOMLDecodeError'\n"
        "    assert str(exc) == 'Invalid statement (at line 1, column 1)'\n"
    )


# --- hashlib ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "data", "expected"),
    [
        ("md5", "b''", "d41d8cd98f00b204e9800998ecf8427e"),
        ("sha1", "b'abc'", "a9993e364706816aba3e25717850c26c9cd0d89d"),
        ("sha256", "b'abc'", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"),
        (
            "blake2b",
            "b'abc'",
            "ba80a53f981c4d0d6a2797b69f12f6e94c212f14685ac4b74b12bb6fdbffa2d17d87c5392aab792dc252d5de4533cc9518d38aa8dbf1925ab92386edd4009923",
        ),
    ],
)
def test_hashlib_known_digests(monty_run: RunMonty, name: str, data: str, expected: str) -> None:
    digest = monty_run(f"import hashlib\nhashlib.{name}({data}).hexdigest()")
    assert digest == expected


def test_hashlib_shake_needs_its_length(monty_run: RunMonty) -> None:
    assert monty_run("import hashlib\nhashlib.shake_128(b'abc').hexdigest(4)") == "5881092d"
    with pytest.raises(MontyRuntimeError):
        monty_run("import hashlib\nhashlib.shake_128(b'abc').digest()")


def test_hashlib_algorithms_available_has_no_extras(monty_run: RunMonty) -> None:
    assert (
        monty_run("import hashlib\nhashlib.algorithms_available == hashlib.algorithms_guaranteed")
        is True
    )


def test_hashlib_file_digest_is_absent(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError):
        monty_run("import hashlib\nhashlib.file_digest")


def test_hashlib_new_rejects_openssl_only_names(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError, match="unsupported hash algorithm sha512_256"):
        monty_run("import hashlib\nhashlib.new('sha512_256')")
    assert monty_run("import hashlib\nhashlib.new('sha-256').name") == "sha256"


def test_hashlib_pbkdf2_hmac_is_pure(monty_run: RunMonty) -> None:
    assert (
        monty_run("import hashlib\nhashlib.pbkdf2_hmac('sha256', b'pw', b'salt', 2).hex()")
        == "061df616343cb988307172e2c3074be63e953b28237ea96184f6a48bec7a8a55"
    )


# --- base64 and binascii ----------------------------------------------------


def test_base64_round_trips(monty_run: RunMonty) -> None:
    assert (
        monty_run(
            "import base64\n"
            "data = bytes(range(256))\n"
            "base64.b64decode(base64.b64encode(data)) == data"
        )
        is True
    )


def test_base64_urlsafe_padded_flag(monty_run: RunMonty) -> None:
    assert monty_run(
        "import base64\n"
        "(base64.urlsafe_b64encode(b'\\xfb\\xef', padded=False), base64.urlsafe_b64decode('--8'))"
    ) == (b"--8", b"\xfb\xef")
    with pytest.raises(MontyRuntimeError, match="Incorrect padding"):
        monty_run("import base64\nbase64.urlsafe_b64decode('--8', padded=True)")


def test_base64_constants_and_absences(monty_run: RunMonty) -> None:
    assert monty_run("import base64\n(base64.MAXBINSIZE, base64.MAXLINESIZE)") == (57, 76)
    with pytest.raises(MontyRuntimeError):
        monty_run("import base64\nbase64.encode")


def test_binascii_error_is_a_value_error_and_incomplete_is_not(monty_run: RunMonty) -> None:
    assert monty_run(
        "import binascii\n"
        "caught = []\n"
        "try:\n"
        "    raise binascii.Error('caught as ValueError')\n"
        "except ValueError as exc:\n"
        "    caught.append(str(exc))\n"
        "try:\n"
        "    raise binascii.Incomplete('partial')\n"
        "except ValueError:\n"
        "    caught.append('wrong')\n"
        "except Exception as exc:\n"
        "    caught.append(str(exc))\n"
        "caught"
    ) == ["caught as ValueError", "partial"]


def test_binascii_hexlify_separators(monty_run: RunMonty) -> None:
    assert monty_run(
        "import binascii\n"
        "("
        "binascii.hexlify(b'abcde', b'-', 2), "
        "binascii.hexlify(b'abcde', b'-', -2), "
        "binascii.hexlify(b'abcd', b'-', 2**31), "
        "binascii.hexlify(b'ab', sep=b'-')"
        ")"
    ) == (b"61-6263-6465", b"6162-6364-65", b"61626364", b"61-62")


def test_binascii_unhexlify_reports_digits_before_length(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError, match="Non-hexadecimal digit found"):
        monty_run("import binascii\nbinascii.unhexlify(b'abz')")
    with pytest.raises(MontyRuntimeError, match="Odd number of hexadecimal digits"):
        monty_run("import binascii\nbinascii.unhexlify(b'abc')")


def test_binascii_ignorechars_is_not_implemented(monty_run: RunMonty) -> None:
    with pytest.raises(
        MontyRuntimeError, match=r"unhexlify\(\) does not yet support keyword arguments"
    ):
        monty_run("import binascii\nbinascii.unhexlify(b'61-62', ignorechars=b'-')")


# --- the divergences this port keeps ---------------------------------------


def test_csv_dict_reader_is_driven_by_its_own_iterator(monty_run: RunMonty) -> None:
    """Monty makes ``iter(reader) is reader`` hold; the core's ``iterate`` recursion does not."""
    monty_run(
        "import csv, io\n"
        "reader = csv.DictReader(io.StringIO('a,b\\r\\n1,2\\r\\n'))\n"
        "assert list(reader) == [{'a': '1', 'b': '2'}]\n"
    )
