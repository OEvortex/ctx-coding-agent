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
from pymonty import Monty, MontyRuntimeError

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


def test_json_dump_reaches_a_container_write_before_encoding_it(monty_run: RunMonty) -> None:
    """A container's first write lands before its contents, but the document is one chunk."""
    monty_run(
        "import json\n"
        "class BadWriter:\n"
        "    write = 5\n"
        "for obj in [[{1}], {'a': {1}}, 1]:\n"
        "    try:\n"
        "        json.dump(obj, BadWriter())\n"
        "        assert False, 'expected a non-callable write to fail'\n"
        "    except TypeError as exc:\n"
        "        assert str(exc) == \"'int' object is not callable\", (obj, str(exc))\n"
        "class Writer:\n"
        "    def __init__(self):\n"
        "        self.chunks = []\n"
        "    def write(self, chunk):\n"
        "        self.chunks.append(chunk)\n"
        "        return 'ignored'\n"
        "writer = Writer()\n"
        "assert json.dump({'a': [1, 2], 'b': 'x'}, writer) is None\n"
        'assert writer.chunks == [\'{"a": [1, 2], "b": "x"}\']\n'
        "assert json.dump('x', Writer(), separators=[1, 2]) is None\n"
        "class FailingWriter:\n"
        "    def write(self, chunk):\n"
        "        raise ValueError('boom')\n"
        "try:\n"
        "    json.dump([1], FailingWriter())\n"
        "    assert False, 'expected the write error to propagate'\n"
        "except ValueError as exc:\n"
        "    assert str(exc) == 'boom'\n"
    )


def test_json_dump_binds_its_arguments_like_cpython(monty_run: RunMonty) -> None:
    monty_run(
        "import io\n"
        "import json\n"
        "def message(fn):\n"
        "    try:\n"
        "        fn()\n"
        "    except TypeError as exc:\n"
        "        return str(exc)\n"
        "    raise AssertionError('expected TypeError')\n"
        "assert message(lambda: json.dump()) == (\n"
        "    \"dump() missing 2 required positional arguments: 'obj' and 'fp'\"\n"
        ")\n"
        "assert message(lambda: json.dump(1)) == (\n"
        "    \"dump() missing 1 required positional argument: 'fp'\"\n"
        ")\n"
        "assert message(lambda: json.dump(1, 2, 3)) == (\n"
        "    'dump() takes 2 positional arguments but 3 were given'\n"
        ")\n"
        "assert message(lambda: json.dump(1, 2, obj=3)) == (\n"
        "    \"dump() got multiple values for argument 'obj'\"\n"
        ")\n"
        "assert message(lambda: json.dump(1, 2, fp=3)) == (\n"
        "    \"dump() got multiple values for argument 'fp'\"\n"
        ")\n"
        "assert message(lambda: json.dump(1, io.StringIO(), bogus=3)) == (\n"
        "    \"JSONEncoder.__init__() got an unexpected keyword argument 'bogus'\"\n"
        ")\n"
    )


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


# --- codec flags -------------------------------------------------------------


def test_codec_flags_are_truth_tested_rather_than_required_to_be_bools(
    monty_run: RunMonty,
) -> None:
    """Every codec flag is read through the sandbox's truth protocol, not `isinstance(bool)`."""
    monty_run(
        "import base64\n"
        "import binascii\n"
        "class Flag:\n"
        "    def __init__(self, result):\n"
        "        self.result = result\n"
        "    def __bool__(self):\n"
        "        return self.result\n"
        "\n"
        "for truthy in (Flag(True), 1, 'x', [0]):\n"
        "    assert base64.b16decode(b'6a', casefold=truthy) == b'j'\n"
        "    assert base64.b32hexdecode(b'co======', casefold=truthy) == b'f'\n"
        "    assert base64.a85encode(b'ab', pad=truthy) == b'@:B3:'\n"
        "    assert base64.a85decode(b'y', foldspaces=truthy) == b'    '\n"
        "    assert binascii.b2a_base64(b'a', newline=truthy) == b'YQ==\\n'\n"
        "    assert binascii.b2a_uu(b'a', backtick=truthy) == b'!80``\\n'\n"
        "    assert binascii.b2a_qp(b'a\\tb', quotetabs=truthy) == b'a=09b'\n"
        "for falsey in (Flag(False), 0, '', []):\n"
        "    assert base64.a85encode(b'ab', pad=falsey) == b'@:B'\n"
        "    assert binascii.b2a_base64(b'a', newline=falsey) == b'YQ=='\n"
        "    assert binascii.b2a_uu(b'a', backtick=falsey) == b'!80  \\n'\n"
        "    assert binascii.b2a_qp(b'a\\tb', quotetabs=falsey) == b'a\\tb'\n"
    )


def test_codec_flags_follow_cpython_argument_order(monty_run: RunMonty) -> None:
    """Which of the data and the flag is converted first is per function in CPython's body."""
    monty_run(
        "import base64\n"
        "import binascii\n"
        "class Raising:\n"
        "    def __bool__(self):\n"
        "        raise ValueError('truth failed')\n"
        "\n"
        "obj = Raising()\n"
        "\n"
        "def fails(code, error, message):\n"
        "    try:\n"
        "        eval(code)\n"
        "        assert False, 'expected ' + error + ' from ' + code\n"
        "    except Exception as exc:\n"
        "        assert type(exc).__name__ == error, (code, type(exc).__name__, exc)\n"
        "        assert str(exc) == message, (code, str(exc))\n"
        "\n"
        "# `b16decode` reads `casefold` before it looks at the input at all.\n"
        "fails('base64.b16decode(5, casefold=obj)', 'ValueError', 'truth failed')\n"
        "fails(\"base64.b16decode(b'zz', casefold=obj)\", 'ValueError', 'truth failed')\n"
        "# `b32decode`/`b32hexdecode` convert the input's type, check `map01`, then read the\n"
        "# flag, and only then validate the data.\n"
        "fails(\n"
        "    'base64.b32hexdecode(5, casefold=obj)',\n"
        "    'TypeError',\n"
        "    \"argument should be a bytes-like object or ASCII string, not 'int'\",\n"
        ")\n"
        "fails(\"base64.b32hexdecode(b'co======', casefold=obj)\", 'ValueError', 'truth failed')\n"
        "fails('base64.b32decode(b\"a\", obj, b\"ab\")', 'ValueError',\n"
        "      'maketrans arguments must have same length')\n"
        "# `a85encode` exports the buffer, then reads foldspaces, wrapcol, pad, adobe.\n"
        "fails(\n"
        "    'base64.a85encode(5, pad=obj)',\n"
        "    'TypeError',\n"
        "    \"a bytes-like object is required, not 'int'\",\n"
        ")\n"
        "fails(\"base64.a85encode(b'abcd', pad=obj)\", 'ValueError', 'truth failed')\n"
        "fails(\"base64.a85encode(b'abcd', foldspaces=obj, wrapcol='x')\", 'ValueError',\n"
        "      'truth failed')\n"
        "fails(\"base64.a85encode(b'abcd', wrapcol='x', pad=obj)\", 'TypeError',\n"
        "      \"'str' object cannot be interpreted as an integer\")\n"
        "# `a85decode` converts the input, reads foldspaces and adobe, then `ignorechars`.\n"
        "fails(\n"
        "    'base64.a85decode(5, foldspaces=obj)',\n"
        "    'TypeError',\n"
        "    \"argument should be bytes, buffer or ASCII string, not 'int'\",\n"
        ")\n"
        "fails(\n"
        "    \"base64.a85decode(b'bad', adobe=True, foldspaces=obj)\",\n"
        "    'ValueError',\n"
        "    'truth failed',\n"
        ")\n"
        "fails(\"base64.a85decode(b'bad', adobe=obj, foldspaces=False)\", 'ValueError',\n"
        "      'truth failed')\n"
        "fails(\n"
        "    \"base64.a85decode(b'bad', adobe=True, ignorechars='x', foldspaces=obj)\",\n"
        "    'ValueError',\n"
        "    'truth failed',\n"
        ")\n"
        "fails(\n"
        "    \"base64.a85decode(b'bad', adobe=True, ignorechars='x')\",\n"
        "    'TypeError',\n"
        "    \"a bytes-like object is required, not 'str'\",\n"
        ")\n"
        "# `binascii` converts the buffer, then the flags in signature order.\n"
        "fails(\n"
        "    \"binascii.b2a_base64('bad', newline=obj)\",\n"
        "    'TypeError',\n"
        "    \"a bytes-like object is required, not 'str'\",\n"
        ")\n"
        "fails(\n"
        "    \"binascii.b2a_uu('bad', backtick=obj)\",\n"
        "    'TypeError',\n"
        "    \"a bytes-like object is required, not 'str'\",\n"
        ")\n"
        "fails(\n"
        "    \"binascii.b2a_qp('bad', quotetabs=obj)\",\n"
        "    'TypeError',\n"
        "    \"a bytes-like object is required, not 'str'\",\n"
        ")\n"
        "fails(\"binascii.b2a_base64(b'a', newline=obj)\", 'ValueError', 'truth failed')\n"
        "fails(\"binascii.b2a_uu(b'a' * 46, backtick=obj)\", 'ValueError', 'truth failed')\n"
        "fails(\"binascii.b2a_qp(b'a', quotetabs=obj)\", 'ValueError', 'truth failed')\n"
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


def test_hashlib_file_digest_and_scrypt_are_absent(monty_run: RunMonty) -> None:
    """The reference implements neither, so neither is surface here."""
    for name in ("file_digest", "scrypt"):
        with pytest.raises(MontyRuntimeError):
            monty_run(f"import hashlib\nhashlib.{name}")


def test_hashlib_new_rejects_openssl_only_names(monty_run: RunMonty) -> None:
    with pytest.raises(MontyRuntimeError, match="unsupported hash algorithm sha512_256"):
        monty_run("import hashlib\nhashlib.new('sha512_256')")
    assert monty_run("import hashlib\nhashlib.new('sha-256').name") == "sha256"


def test_hashlib_pbkdf2_hmac_is_pure(monty_run: RunMonty) -> None:
    assert (
        monty_run("import hashlib\nhashlib.pbkdf2_hmac('sha256', b'pw', b'salt', 2).hex()")
        == "061df616343cb988307172e2c3074be63e953b28237ea96184f6a48bec7a8a55"
    )


def test_hash_methods_are_method_descriptors_on_the_class(monty_run: RunMonty) -> None:
    """`update`/`digest`/`hexdigest`/`copy` are reachable on the type, as CPython's are."""
    monty_run(
        "import hashlib\n"
        "from hashlib import blake2b, blake2s\n"
        "for cls in (blake2b, blake2s):\n"
        "    digest = cls(b'abc')\n"
        "    cls.update(digest, b'def')\n"
        "    assert cls.digest(digest) == cls(b'abcdef').digest()\n"
        "    assert cls.hexdigest(digest) == cls(b'abcdef').hexdigest()\n"
        "    assert cls.copy(digest).hexdigest() == digest.hexdigest()\n"
        "    assert digest.update(b'def') is None\n"
        "hash_value = hashlib.sha256()\n"
        "type(hash_value).update(hash_value, b'foo')\n"
        "assert type(hash_value).digest(hash_value) == hashlib.sha256(b'foo').digest()\n"
        "xof = hashlib.shake_128(b'foo')\n"
        "assert type(xof).digest(xof, 4) == hashlib.shake_128(b'foo').digest(4)\n"
        "assert type(xof).hexdigest(xof, 4) == hashlib.shake_128(b'foo').hexdigest(4)\n"
        "assert repr(blake2b.update) == \"<method 'update' of '_blake2.blake2b' objects>\"\n"
        "assert repr(type(hash_value).digest) == (\n"
        "    \"<method 'digest' of '_hashlib.HASH' objects>\"\n"
        ")\n"
        "assert repr(type(xof).hexdigest) == (\n"
        "    \"<method 'hexdigest' of '_hashlib.HASHXOF' objects>\"\n"
        ")\n"
        "for bad, name in ((hashlib.sha256(), '_hashlib.HASH'), (5, 'int'), (None, 'NoneType')):\n"
        "    try:\n"
        "        blake2b.update(bad, b'x')\n"
        "        assert False, 'expected TypeError'\n"
        "    except TypeError as exc:\n"
        "        assert str(exc) == (\n"
        "            \"descriptor 'update' for '_blake2.blake2b' objects doesn't apply to a '\"\n"
        '            + name + "\' object"\n'
        "        )\n"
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


# --- the object model of the csv readers and writers ------------------------


def test_csv_readers_and_dict_readers_are_their_own_iterators(monty_run: RunMonty) -> None:
    monty_run(
        "import csv\n"
        "reader = csv.reader(['a,b', '1,2'])\n"
        "assert iter(reader) is reader\n"
        "assert next(reader) == ['a', 'b']\n"
        "assert reader.line_num == 1\n"
        "dict_reader = csv.DictReader(['a,b', '1,2'])\n"
        "assert iter(dict_reader) is dict_reader\n"
        "assert list(dict_reader) == [{'a': '1', 'b': '2'}]\n"
        "assert dict_reader.line_num == 2\n"
        "assert str(type(reader)) == \"<class '_csv.reader'>\"\n"
        "assert str(type(dict_reader.reader)) == \"<class '_csv.reader'>\"\n"
        "assert repr(reader).startswith('<_csv.reader object at 0x')\n"
    )


def test_csv_classes_answer_introspection_like_cpython(monty_run: RunMonty) -> None:
    monty_run(
        "import csv\n"
        "class Sink:\n"
        "    def write(self, text):\n"
        "        return len(text)\n"
        "for ty, qualname, module in [\n"
        "    (csv.DictReader, 'DictReader', 'csv'),\n"
        "    (csv.DictWriter, 'DictWriter', 'csv'),\n"
        "    (csv.Error, 'Error', '_csv'),\n"
        "    (type(csv.reader([])), 'reader', '_csv'),\n"
        "    (type(csv.writer(Sink())), 'writer', '_csv'),\n"
        "]:\n"
        "    assert ty.__name__ == qualname\n"
        "    assert ty.__qualname__ == qualname\n"
        "    assert ty.__module__ == module\n"
        "dict_reader = csv.DictReader(['a,b', '1,2'])\n"
        "assert isinstance(dict_reader, csv.DictReader)\n"
        "assert type(dict_reader) is csv.DictReader\n"
        "dict_writer = csv.DictWriter(Sink(), fieldnames=['a'])\n"
        "assert isinstance(dict_writer, csv.DictWriter)\n"
        "assert str(type(dict_reader)) == \"<class 'csv.DictReader'>\"\n"
        "try:\n"
        "    csv.DictReader(delimiter=';')\n"
        "    assert False, 'expected TypeError'\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == (\n"
        "        \"DictReader.__init__() missing 1 required positional argument: 'f'\"\n"
        "    )\n"
    )


def test_csv_reader_and_writer_refuse_new_attributes_as_cpython_does(monty_run: RunMonty) -> None:
    monty_run(
        "import csv\n"
        "reader = csv.reader([])\n"
        "for name in ('line_num', 'dialect'):\n"
        "    try:\n"
        "        setattr(reader, name, 1)\n"
        "        assert False, 'expected AttributeError'\n"
        "    except AttributeError as exc:\n"
        "        assert str(exc) == 'readonly attribute'\n"
        "try:\n"
        "    reader.nope = 1\n"
        "except AttributeError as exc:\n"
        "    assert str(exc) == (\n"
        "        \"'_csv.reader' object has no attribute 'nope' \"\n"
        "        'and no __dict__ for setting new attributes'\n"
        "    )\n"
        "class Sink:\n"
        "    def write(self, text):\n"
        "        return len(text)\n"
        "try:\n"
        "    csv.writer(Sink()).nope = 1\n"
        "except AttributeError as exc:\n"
        "    assert str(exc) == (\n"
        "        \"'_csv.writer' object has no attribute 'nope' \"\n"
        "        'and no __dict__ for setting new attributes'\n"
        "    )\n"
    )


def test_csv_dialect_instances_report_the_private_type(monty_run: RunMonty) -> None:
    """``csv.get_dialect()`` hands back ``_csv.Dialect`` objects, as the reference does."""
    monty_run(
        "import csv\n"
        "made = csv.Dialect(delimiter=';')\n"
        "assert str(type(made)) == \"<class '_csv.Dialect'>\"\n"
        "assert str(type(csv.get_dialect('excel'))) == \"<class '_csv.Dialect'>\"\n"
        "assert type(made) is type(csv.excel)\n"
        "assert made.delimiter == ';'\n"
        # csv.md: the type prints qualified while ``__name__`` stays bare, as CPython's does.
        "assert type(made).__name__ == 'Dialect'\n"
        "assert csv.Dialect.__name__ == 'Dialect'\n"
    )


# --- hashlib objects ---------------------------------------------------------


def test_hash_objects_carry_the_reference_type_names(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "assert str(type(hashlib.sha256())) == \"<class '_hashlib.HASH'>\"\n"
        "assert str(type(hashlib.shake_256())) == \"<class '_hashlib.HASHXOF'>\"\n"
        "assert str(type(hashlib.blake2b())) == \"<class '_blake2.blake2b'>\"\n"
        "assert str(type(hashlib.blake2s())) == \"<class '_blake2.blake2s'>\"\n"
        "assert type(hashlib.blake2b()) is hashlib.blake2b\n"
        "assert type(hashlib.sha256()) is type(hashlib.md5())\n"
        "assert type(hashlib.shake_128()) is not type(hashlib.sha256())\n"
    )


def test_hash_object_reprs_and_attributes(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "assert repr(hashlib.sha256()).startswith('<sha256 _hashlib.HASH object @ 0x')\n"
        "assert repr(hashlib.shake_128()).startswith('<shake_128 _hashlib.HASHXOF object @ 0x')\n"
        "assert repr(hashlib.blake2b()).startswith('<_blake2.blake2b object at 0x')\n"
        "assert (hashlib.sha256().name, hashlib.sha256().digest_size) == ('sha256', 32)\n"
        "assert hashlib.sha3_512().block_size == 72\n"
        "assert hashlib.blake2b(digest_size=16).digest_size == 16\n"
        "assert (hashlib.blake2b.MAX_DIGEST_SIZE, hashlib.blake2s().SALT_SIZE) == (64, 8)\n"
    )


def test_hash_attributes_are_read_only(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "try:\n"
        "    hashlib.shake_128().digest_size = 1\n"
        "except AttributeError as exc:\n"
        "    expected = (\"attribute 'digest_size' of \"\n"
        "        \"'_hashlib.HASHXOF' objects is not writable\")\n"
        "    assert str(exc) == expected\n"
        "try:\n"
        "    hashlib.sha256().foo = 1\n"
        "except AttributeError as exc:\n"
        "    assert str(exc) == (\n"
        "        \"'_hashlib.HASH' object has no attribute 'foo'\"\n"
        '        " and no __dict__ for setting new attributes"\n'
        "    )\n"
    )


def test_shake_length_errors(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "cases = ((-1, 'Cannot convert negative int'), (2 ** 29, 'length is too large'))\n"
        "for length, message in cases:\n"
        "    try:\n"
        "        hashlib.shake_128().digest(length)\n"
        "    except ValueError as exc:\n"
        "        assert str(exc) == message\n"
        "try:\n"
        "    hashlib.shake_128().hexdigest(2 ** 64)\n"
        "except OverflowError as exc:\n"
        "    assert str(exc) == 'Python int too large for C unsigned long'\n"
        "try:\n"
        "    hashlib.shake_128().digest()\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == \"digest() missing required argument 'length' (pos 1)\"\n"
    )


def test_update_and_digest_arity_errors(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "try:\n"
        "    hashlib.md5(b'a').update(data=b'b')\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == 'HASH.update() takes no keyword arguments'\n"
        "try:\n"
        "    hashlib.blake2b().digest(1)\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == 'blake2b.digest() takes no arguments (1 given)'\n"
        "try:\n"
        "    hashlib.sha256().update('x')\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == 'Strings must be encoded before hashing'\n"
    )


def test_blake2_parameter_checks(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "for kwargs, message in (\n"
        "    ({'digest_size': 65},\n"
        "     'digest_size for blake2b must be between 1 and 64 bytes, got 65'),\n"
        "    ({'key': b'k' * 65}, 'maximum key length is 64 bytes, got 65'),\n"
        "    ({'person': b'k' * 17}, 'maximum person length is 16 bytes, got 17'),\n"
        "    ({'depth': 0}, \"'depth' must be between 1 and 255\"),\n"
        "):\n"
        "    try:\n"
        "        hashlib.blake2b(**kwargs)\n"
        "    except ValueError as exc:\n"
        "        assert str(exc) == message\n"
        "try:\n"
        "    hashlib.blake2b(digest_size=True).digest_size\n"
        "except Exception:\n"
        "    assert False, 'a bool is an int for blake2b'\n"
        "assert hashlib.blake2b(digest_size=True).digest_size == 1\n"
    )


def test_new_resolves_openssl_aliases_and_rejects_the_rest(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "assert hashlib.new('SHA-256').name == 'sha256'\n"
        "assert hashlib.new('sha3-256').name == 'sha3_256'\n"
        "assert hashlib.new('blake2b512').name == 'blake2b'\n"
        "assert type(hashlib.new('blake2s')) is hashlib.blake2s\n"
        "for bad in ('nope', 'Blake2b', 'SHAKE_128', 'Sha3_256'):\n"
        "    try:\n"
        "        hashlib.new(bad)\n"
        "    except ValueError as exc:\n"
        "        assert str(exc) == 'unsupported hash algorithm ' + bad\n"
        "try:\n"
        "    hashlib.new(1)\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == \"new() argument 'name' must be str, not int\"\n"
    )


def test_pbkdf2_hmac_errors(monty_run: RunMonty) -> None:
    monty_run(
        "import hashlib\n"
        "try:\n"
        "    hashlib.pbkdf2_hmac('sha256', b'pw', b'salt', 0)\n"
        "except ValueError as exc:\n"
        "    assert str(exc) == 'iteration value must be greater than 0.'\n"
        "try:\n"
        "    hashlib.pbkdf2_hmac('sha256', b'pw', b'salt', 1, 0)\n"
        "except ValueError as exc:\n"
        "    assert str(exc) == 'key length must be greater than 0.'\n"
        "try:\n"
        "    hashlib.pbkdf2_hmac('sha256', 'pw', b'salt', 1)\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == \"a bytes-like object is required, not 'str'\"\n"
        "try:\n"
        "    hashlib.pbkdf2_hmac('sha256', b'pw', b'salt')\n"
        "except TypeError as exc:\n"
        "    assert str(exc) == \"pbkdf2_hmac() missing required argument 'iterations' (pos 4)\"\n"
    )


# --- whole-file conformance for the data modules -----------------------------


def test_tomllib_values_are_sandbox_values(monty_run: RunMonty) -> None:
    monty_run(
        "import tomllib\n"
        "from datetime import datetime, timedelta, timezone\n"
        "doc = tomllib.loads(\n"
        "    'dt = 1979-05-27T07:32:00.1234567Z\\n'\n"
        "    'local = 1979-05-27T00:32:00\\n'\n"
        "    'day = 1979-05-27\\n'\n"
        "    'clock = 07:32:00.5\\n'\n"
        "    'offset = 1979-05-27T00:32:00-07:00'\n"
        ")\n"
        "assert type(doc['dt']) is datetime\n"
        "assert doc['dt'].tzinfo is timezone.utc\n"
        "assert doc['dt'] == datetime(1979, 5, 27, 7, 32, 0, 123456, tzinfo=timezone.utc)\n"
        "assert type(doc['local']) is datetime and doc['local'].tzinfo is None\n"
        "assert type(doc['day']).__name__ == 'date'\n"
        "assert type(doc['clock']).__name__ == 'time'\n"
        "assert doc['clock'].microsecond == 500000\n"
        "assert doc['offset'].utcoffset() == timedelta(hours=-7)\n"
        "assert str(type(doc['dt'])) == \"<class 'datetime.datetime'>\"\n"
        "assert type(tomllib.loads('a = 1')) is dict\n"
    )


@pytest.mark.parametrize(
    ("source", "message"),
    [
        ("?", "Invalid statement (at line 1, column 1)"),
        (
            "a = 1 b = 2",
            "Expected newline or end of document after a statement (at line 1, column 7)",
        ),
        ("a", "Expected '=' after a key in a key/value pair (at end of document)"),
        (
            "a = 1979-05-27T07:32:60",
            "Expected newline or end of document after a statement (at line 1, column 21)",
        ),
        ("a = 0000-01-01", "Invalid date or datetime (at line 1, column 5)"),
        (
            "a = 1979-05-32",
            "Expected newline or end of document after a statement (at line 1, column 9)",
        ),
        ('a = "x', "Unterminated string (at end of document)"),
        (
            'a = "\\uD800"',
            "Escaped character is not a Unicode scalar value (at line 1, column 12)",
        ),
        ("a = {b = 1, b = 2}", "Duplicate inline table key 'b' (at line 1, column 18)"),
        ("a = 1\na = 2", "Cannot overwrite a value (at end of document)"),
        ("[a]\n[a]", "Cannot declare ('a',) twice (at line 2, column 3)"),
        ("a = []\n[[a]]", "Cannot mutate immutable namespace ('a',) (at line 2, column 4)"),
        ('a = "\\q"', "Unescaped '\\' in a string (at line 1, column 8)"),
    ],
)
def test_tomllib_decode_error_messages(monty_run: RunMonty, source: str, message: str) -> None:
    code = (
        "import tomllib\n"
        "try:\n"
        f"    tomllib.loads({source!r})\n"
        "    assert False, 'expected TOMLDecodeError'\n"
        "except tomllib.TOMLDecodeError as exc:\n"
        "    assert str(exc) == " + repr(message) + "\n"
    )
    monty_run(code)


def test_tomllib_integer_digit_limit_is_a_plain_value_error(monty_run: RunMonty) -> None:
    monty_run(
        "import tomllib\n"
        "try:\n"
        "    tomllib.loads('x = ' + '1' * 4301)\n"
        "    assert False, 'expected ValueError'\n"
        "except tomllib.TOMLDecodeError:\n"
        "    assert False, 'the digit limit is a plain ValueError'\n"
        "except ValueError as exc:\n"
        "    assert str(exc).startswith(\n"
        "        'Exceeds the limit (4300 digits) for integer string conversion'\n"
        "    )\n"
        "assert tomllib.loads('x = 0x' + 'f' * 5000)['x'] == int('f' * 5000, 16)\n"
    )


def test_tomllib_key_part_limit_and_nesting_cap(monty_run: RunMonty) -> None:
    monty_run(
        "import tomllib\n"
        "try:\n"
        "    tomllib.loads('.'.join(['a'] * 1001) + ' = 1')\n"
        "    assert False, 'expected RecursionError'\n"
        "except RecursionError as exc:\n"
        "    assert str(exc) == 'TOML key has more than the allowed 1000 parts'\n"
        "nested = tomllib.loads('.'.join(['a'] * 1000) + ' = 1')\n"
        "for _ in range(999):\n"
        "    nested = nested['a']\n"
        "assert nested == {'a': 1}\n"
        "assert tomllib.loads('x = ' + '{a = ' * 100 + '1' + '}' * 100)['x'] == (\n"
        "    tomllib.loads('x = ' + '{a = ' * 100 + '1' + '}' * 100)['x']\n"
        ")\n"
        "try:\n"
        "    tomllib.loads('x = ' + '[' * 10_000 + '1' + ']' * 10_000)\n"
        "    assert False, 'expected RecursionError'\n"
        "except RecursionError as exc:\n"
        "    assert str(exc) == 'maximum recursion depth exceeded'\n"
    )


def test_tomllib_normalises_crlf_and_keeps_tables_in_order(monty_run: RunMonty) -> None:
    monty_run(
        "import tomllib\n"
        "assert tomllib.loads('a = 1\\r\\nb = 2\\r\\n') == {'a': 1, 'b': 2}\n"
        "assert tomllib.loads('x = \"\"\"a\\r\\nb\"\"\"')['x'] == 'a\\nb'\n"
        "doc = tomllib.loads('[[p]]\\nn = 1\\n[[p]]\\nn = 2\\n[q]\\nm = 3')\n"
        "assert list(doc) == ['p', 'q']\n"
        "assert doc['p'] == [{'n': 1}, {'n': 2}]\n"
    )


def test_json_dumps_honours_the_recursion_ceiling(pool: Monty) -> None:
    """The encoder stops at the session's ceiling; ``sys.setrecursionlimit`` is the missing hook.

    The reference exposes a lowering-only ``sys.setrecursionlimit()`` in its test builds, which is
    what ``json__dumps_recursion`` uses. The ceiling itself is honoured today, so the encoder
    raises ``RecursionError`` for a structure deeper than the configured limit.
    """
    deep = ["x = [1]\n", "for _ in range(50):\n", "    x = [x]\n"]
    with pool.checkout(limits={"max_recursion_depth": 20}) as limited:
        with pytest.raises(MontyRuntimeError, match="maximum recursion depth exceeded"):
            limited.feed_run("import json\n" + "".join(deep) + "json.dumps(x)\n")
        assert limited.feed_run("import json\njson.dumps([1, [2, [3]]])") == "[1, [2, [3]]]"
