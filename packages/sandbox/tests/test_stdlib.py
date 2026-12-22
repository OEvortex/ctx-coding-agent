"""The reimplemented standard library: each module against CPython, run side by side.

Every pure case runs twice — once in a sandbox session, once in a host namespace built from the
same source — and the two results must agree through ``repr``. Snippets are line lists or raw
strings, so no case depends on Python's own escape processing by accident. Cases where this port
deliberately answers differently (its own identity in ``sys``, phase stubs) are pinned explicitly,
and :func:`test_every_registered_module_is_covered` keeps the table in step with the registry.
"""

from __future__ import annotations

import ast
import builtins

import pytest
from conftest import RunMonty
from sandbox import Monty, MontyRuntimeError
from sandbox.rt.stdlib import BUILDERS, UNSUPPORTED


def case(module: str, *lines: str) -> tuple[str, str]:
    """One case: the module to import and the snippet, given line by line."""
    return module, "\n".join(lines)


#: ``(module, code)`` — run in the sandbox and on the host; the ``repr`` of both must match.
CPYTHON_CASES: list[tuple[str, str]] = [
    # math
    case("math", r"math.gcd(12, 18), math.sqrt(16), round(math.pi, 4)"),
    case(
        "math", r"math.isclose(1, 1.0000001), math.factorial(5), math.comb(5, 2), math.perm(5, 2)"
    ),
    case("math", r"math.dist((0, 0), (3, 4)), math.prod([1, 2, 3]), math.fsum([0.1] * 10)"),
    case("math", r"math.floor(-2.5), math.ceil(-2.5), math.trunc(-2.5), math.copysign(3, -1)"),
    case(
        "math", r"math.isinf(math.inf), math.isnan(math.nan), round(math.e, 6), round(math.tau, 6)"
    ),
    case("math", r"math.log(math.e), math.pow(2, 10), math.isqrt(17), math.lcm(4, 6)"),
    case("math", r"math.modf(1.5), math.frexp(8.0), math.degrees(math.pi), math.radians(180)"),
    case("math", r"math.hypot(3, 4), math.fabs(-2), math.cbrt(27), math.remainder(7, 3)"),
    case("math", r"math.nextafter(1.0, 2.0), math.ulp(1.0), math.expm1(0), math.log1p(0)"),
    case("math", r"math.gamma(5), round(math.lgamma(5), 6), math.erf(1), math.exp2(3)"),
    # statistics
    case("statistics", r"statistics.mean([1, 2, 3]), statistics.median([3, 1, 2])"),
    case(
        "statistics", r"round(statistics.stdev([1, 2, 3, 4]), 4), statistics.mode(['a', 'b', 'b'])"
    ),
    case("statistics", r"statistics.quantiles([1, 2, 3, 4], n=2), statistics.fmean([1, 2])"),
    case("statistics", r"statistics.median_low([1, 2, 3]), statistics.median_high([1, 2, 3])"),
    case("statistics", r"round(statistics.variance([1, 2, 3]), 4), statistics.multimode('aab')"),
    # decimal
    case("decimal", r"str(decimal.Decimal('0.1') + decimal.Decimal('0.2'))"),
    case("decimal", r"str(decimal.Decimal(1) / decimal.Decimal(3))[:8]"),
    case("decimal", r"decimal.Decimal('1.5').quantize(decimal.Decimal('1'))"),
    case("decimal", r"round(decimal.Decimal('2.675'), 2), decimal.Decimal('2') * 3"),
    case("decimal", r"str(decimal.Decimal('1e3')), decimal.Decimal('1') < decimal.Decimal('2')"),
    # random (seeded, so the Mersenne Twister stream must be CPython's)
    case("random", r"random.seed(7), round(random.random(), 6), random.randint(1, 10)"),
    case(
        "random",
        r"random.seed(1), [random.randint(1, 10) for _ in range(3)], random.choice('abc')",
    ),
    case("random", r"random.seed(3), random.getrandbits(8), round(random.uniform(0, 1), 4)"),
    case("random", r"random.seed(5), random.sample([1, 2, 3, 4], 2), random.randrange(0, 10, 2)"),
    # json
    case("json", r"json.dumps({'b': 1, 'a': [1, 2]}, sort_keys=True)"),
    case(
        "json", r"""json.loads('{"x": [1, null, true]}'), json.dumps([1, 2.5, 'a', None, True])"""
    ),
    case("json", r"json.dumps({'a': 1}, indent=2), json.dumps({}, separators=(',', ':'))"),
    case("json", r"json.loads('[1, 2]', parse_int=float), json.dumps('\u00e9')"),
    # re
    case(
        "re",
        r"m = re.match(r'(\w+)@(\w+)', 'a@b')",
        r"m.group(1), m.group(2), re.findall(r'\d+', 'a1b22')",
    ),
    case("re", r"re.sub(r'a', 'b', 'aa'), re.split(r',', 'a,b')"),
    case(
        "re",
        r"re.escape('a.b'), re.search(r'b', 'abc').span(), re.fullmatch(r'a+', 'aaa') is not None",
    ),
    case("re", r"[m.group(0) for m in re.finditer(r'\d', 'a1b2')]"),
    case("re", r"re.sub(r'\d', lambda m: m.group(0) * 2, 'a1b2')"),
    case("re", r"m = re.match(r'(?P<x>a)(?P<y>b)', 'ab')", r"m.groupdict()"),
    # string
    case("string", r"string.digits, string.hexdigits, string.ascii_lowercase[:3]"),
    case("string", r"string.capwords('hello world'), string.printable[:5]"),
    # textwrap
    case("textwrap", r"textwrap.wrap('one two three four', width=9)", r"textwrap.dedent('  a')"),
    case("textwrap", r"textwrap.shorten('a b c d', 5), textwrap.indent('a', '> ')"),
    case("textwrap", r"textwrap.fill('one two', width=3)"),
    # unicodedata
    case("unicodedata", r"unicodedata.normalize('NFC', 'é'), unicodedata.category('A')"),
    case("unicodedata", r"unicodedata.name('A'), unicodedata.combining('a')"),
    # html / keyword
    case("html", r"html.escape('<a & b>'), html.unescape('&lt;x&gt;')"),
    case(
        "keyword",
        r"keyword.iskeyword('class'), keyword.iskeyword('match'), keyword.issoftkeyword('match')",
    ),
    case("keyword", r"'if' in keyword.kwlist, 'match' in keyword.softkwlist"),
    # itertools
    case(
        "itertools",
        r"list(itertools.islice(itertools.count(5), 3)), list(itertools.chain('ab', 'cd'))",
    ),
    case("itertools", r"list(itertools.accumulate([1, 2, 3]))"),
    case("itertools", r"list(itertools.starmap(pow, [(2, 3)]))"),
    case("itertools", r"list(itertools.takewhile(lambda x: x < 3, [1, 2, 3, 1]))"),
    case("itertools", r"list(itertools.dropwhile(lambda x: x < 3, [1, 2, 3, 1]))"),
    case(
        "itertools",
        r"list(itertools.filterfalse(bool, [0, 1, 0])), list(itertools.pairwise('ab'))",
    ),
    case("itertools", r"list(itertools.compress('abcd', [1, 0, 1, 0]))"),
    case("itertools", r"list(itertools.repeat('x', 2)), list(itertools.tee([1, 2])[0])"),
    case("itertools", r"[k for k, _ in itertools.groupby('aab')]"),
    case("itertools", r"[list(g) for _, g in itertools.groupby('aab')]"),
    case("itertools", r"list(itertools.islice(itertools.cycle('ab'), 5))"),
    # functools
    case(
        "functools",
        r"functools.reduce(lambda a, b: a + b, [1, 2, 3]), functools.reduce(pow, [2, 3])",
    ),
    case("functools", r"functools.reduce(lambda a, b: a + b, [], 10)"),
    case("functools", r"functools.partial(pow, 2)(10), type(functools.partial(pow, 2)).__name__"),
    case(
        "functools",
        r"@functools.lru_cache(maxsize=None)",
        r"def sq(x):",
        r"    return x * x",
        r"sq(4), sq(4)",
    ),
    case("functools", r"@functools.cache", r"def inc(x):", r"    return x + 1", r"inc(1), inc(1)"),
    # collections
    case(
        "collections",
        r"dict(collections.Counter('aab')), collections.Counter('aab').most_common(1)",
    ),
    case(
        "collections",
        r"d = collections.deque([1, 2], maxlen=3)",
        r"d.append(3)",
        r"d.appendleft(0)",
        r"(list(d), len(d))",
    ),
    case("collections", r"d = collections.deque([1, 2])", r"d.pop(), d.popleft()"),
    case(
        "collections",
        r"P = collections.namedtuple('P', 'x y')",
        r"p = P(1, 2)",
        r"(p.x, p.y, tuple(p), p[0], P._fields)",
    ),
    case("collections", r"d = collections.defaultdict(list)", r"d['a'].append(1)", r"dict(d)"),
    case("collections", r"d = collections.defaultdict(int)", r"d['k'] + 1"),
    # heapq / bisect
    case("heapq", r"h = [3, 1, 2]", r"heapq.heapify(h)", r"heapq.heappop(h)"),
    case("heapq", r"heapq.nlargest(2, [5, 1, 4]), heapq.nsmallest(2, [5, 1, 4])"),
    case("heapq", r"h = []", r"heapq.heappush(h, 2), heapq.heappush(h, 1)", r"heapq.heappop(h)"),
    case("heapq", r"list(heapq.merge([1, 3], [2, 4]))"),
    case("bisect", r"bisect.bisect_left([1, 3, 5], 3), bisect.bisect_right([1, 3, 5], 3)"),
    case("bisect", r"a = [1, 3]", r"bisect.insort(a, 2)", r"a"),
    # copy
    case("copy", r"a = [1, [2]]", r"b = copy.deepcopy(a)", r"b[1].append(3)", r"(a, b)"),
    case(
        "copy",
        r"class P:",
        r"    def __init__(self, x):",
        r"        self.x = x",
        r"q = P([1])",
        r"r = copy.deepcopy(q)",
        r"r.x.append(2)",
        r"(q.x, r.x, r is q, r.x is q.x)",
    ),
    case("copy", r"s = [1]", r"copy.copy(s) is s"),
    case(
        "copy",
        r"class P:",
        r"    def __init__(self, x):",
        r"        self.x = x",
        r"copy.copy(P(1)).x",
    ),
    # operator
    case("operator", r"operator.add(1, 2), operator.itemgetter(1)([10, 20])"),
    case("operator", r"operator.methodcaller('upper')('ab'), operator.itemgetter(0, 1)('ab')"),
    case("operator", r"operator.contains([1], 1), operator.truth([]), operator.neg(3)"),
    case(
        "operator",
        r"class P:",
        r"    def __init__(self):",
        r"        self.x = 3",
        r"operator.attrgetter('x')(P())",
    ),
    case("operator", r"repr(operator.attrgetter('x')), repr(operator.itemgetter(1))"),
    # base64 / binascii / hashlib
    case("base64", r"base64.b64encode(b'hello'), base64.b64decode(b'aGVsbG8=')"),
    case("base64", r"base64.urlsafe_b64encode(b'\xfb\xff'), base64.b32encode(b'ab')"),
    case("binascii", r"binascii.hexlify(b'\x01\x02'), binascii.crc32(b'abc')"),
    case("binascii", r"binascii.a2b_base64(b'aGk='), binascii.b2a_base64(b'hi')"),
    case("hashlib", r"hashlib.sha256(b'abc').hexdigest(), hashlib.md5(b'').hexdigest()"),
    case("hashlib", r"hashlib.pbkdf2_hmac('sha256', b'p', b's', 1).hex()[:8]"),
    case("hashlib", r"hashlib.new('sha1', b'').hexdigest(), len(hashlib.sha3_256(b'').digest())"),
    # csv
    case("csv", r"list(csv.reader(['a,b', '1,2'])), list(csv.DictReader(['a,b', '1,2']))"),
    case("csv", r"list(csv.DictReader(['a,b', '1,2'], fieldnames=['x', 'y']))"),
    # io
    case("io", r"s = io.StringIO()", r"s.write('hi')", r"s.getvalue()"),
    case("io", r"b = io.BytesIO(b'abc')", r"(b.read(2), b.tell())"),
    case("io", r"s = io.StringIO('a')", r"s.write('b')", r"(s.getvalue(), s.tell())"),
    # datetime
    case(
        "datetime", r"datetime.date(2024, 1, 31).isoformat(), datetime.date(2024, 1, 31).weekday()"
    ),
    case("datetime", r"str(datetime.timedelta(days=1, seconds=3600))"),
    case("datetime", r"str(datetime.datetime(2024, 1, 1) + datetime.timedelta(days=1))"),
    case("datetime", r"datetime.datetime(2024, 5, 1).strftime('%Y-%m-%d %H:%M')"),
    case("datetime", r"datetime.datetime(2024, 1, 1, tzinfo=datetime.UTC).isoformat()"),
    case("datetime", r"datetime.datetime(2024, 1, 2) - datetime.datetime(2024, 1, 1)"),
    # time
    case("time", r"time.strftime('%Y', time.gmtime(0)), type(time.time()).__name__"),
    case("time", r"time.strftime('%H:%M', (2024, 1, 1, 13, 45, 0, 0, 1, 0))"),
    # errno / stat / types / ast
    case("errno", r"errno.ENOENT, errno.errorcode[errno.ENOENT]"),
    case("stat", r"stat.S_ISDIR(stat.S_IFDIR), stat.S_ISREG(stat.S_IFREG), stat.filemode(0o755)"),
    # types.md: `SimpleNamespace` and the other class-shaped names are absent from the module.
    case("types", r"isinstance(None, types.NoneType), isinstance(..., types.EllipsisType)"),
    case("ast", r"""ast.literal_eval('[1, {"a": 2}]'), ast.literal_eval('(1, 2)')"""),
    # typing
    case("typing", r"typing.cast(int, 'x'), typing.TYPE_CHECKING"),
    case("typing", r"typing.List[int], typing.Dict[str, int]"),
    # os / posixpath / tomllib
    case(
        "os.path",
        r"os.path.join('a', 'b'), os.path.basename('/x/y.py'), os.path.splitext('a.tar.gz')",
    ),
    case(
        "posixpath",
        r"posixpath.normpath('a//b/../c'), posixpath.isabs('/a'), posixpath.dirname('/x/y.py')",
    ),
    case("os", r"os.sep, os.linesep, os.name, os.curdir, os.pardir"),
    case("os", r"os.fspath('a'), os.sep + os.path.join('a', 'b')"),
    case("pathlib", r"pathlib.Path('/a/b.py').suffix, pathlib.Path('a') / 'b'"),
    case("tomllib", r"""tomllib.loads('a = 1\n[b]')"""),
    # the vendored pure-Python set
    case("colorsys", r"colorsys.rgb_to_hsv(1.0, 0.0, 0.0), colorsys.hls_to_rgb(0.0, 1.0, 1.0)"),
    case("difflib", r"list(difflib.unified_diff(['a'], ['b'], lineterm=''))[2:]"),
    case("difflib", r"difflib.get_close_matches('appel', ['ape', 'apple', 'peach'])"),
    case("fnmatch", r"fnmatch.fnmatch('a.py', '*.py'), fnmatch.fnmatch('a.py', '*.md')"),
    case("quopri", r"quopri.encodestring(b'hello=world'), quopri.decodestring(b'a=3Db')"),
    case("shlex", r"""shlex.split('a "b c"'), shlex.quote('a b')"""),
]

#: ``(module, code, expected)`` where this port answers differently on purpose.
SANDBOX_CASES: list[tuple[str, str, object]] = [
    ("sys", "sys.platform", "monty"),
    ("os", "os.getcwd(), os.getcwdb()", ("/", b"/")),
    ("sys", "sys.maxsize > 0, sys.byteorder, sys.version_info[0]", (True, "little", 3)),
    ("sys", "sys.float_info.dig, sys.maxunicode", (15, 0x10FFFF)),
    ("sys", "sys.argv, sys.prefix, sys.executable", (["main.py"], "", "")),
    ("sys", "sorted(sys.modules), sys.modules['sys'] is sys", (["sys"], True)),
    # the vendored markup modules import on their own, not only through ``import html``
    ("_markupbase", "_markupbase.ParserBase.__name__", "ParserBase"),
    # ``gc`` is the reference's test-hook collector: the flag is state, the sweep is the host's
    ("gc", "gc.collect(), gc.isenabled()", (0, True)),
    ("gc", "gc.disable()\ngc.isenabled()", False),
    ("gc", "gc.disable()\ngc.enable()\ngc.isenabled()", True),
    (
        "html.parser",
        """class P(html.parser.HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []
    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, attrs))
p = P()
p.feed('<a href="x">hi</a><br>')
p.tags""",
        [("a", [("href", "x")]), ("br", [])],
    ),
    # a union of typing forms prints as its members joined by "|", as the reference's does
    (
        "typing",
        "repr(typing.Optional[int]), repr(typing.Union[int, str])",
        ("int | None", "int | str"),
    ),
    # ``annotationlib``: ``Format``'s members are plain ints, and a forward reference prints
    # CPython's way (``docs/limitations/typing.md``).
    (
        "annotationlib",
        "annotationlib.Format.STRING, annotationlib.Format.FORWARDREF, "
        "repr(annotationlib.ForwardRef('Later'))",
        (4, 3, "ForwardRef('Later')"),
    ),
    # ``docs/limitations/{re,string,unicodedata}.md``: the reference has no ``re.subn``, no
    # ``string.Template``/``Formatter`` and only six ``unicodedata`` queries.
    ("re", "hasattr(re, 'subn'), hasattr(re, 'purge'), hasattr(re, 'U')", (False, False, False)),
    # ``types/re_pattern.rs`` stores the flags it was handed: no ``re.UNICODE`` bit.
    ("re", "re.compile(r'a').pattern, re.compile(r'a', re.IGNORECASE).flags", ("a", 2)),
    # CPython 3.15's ``fnmatch.translate`` ends its pattern with ``\z``; older hosts emit ``\Z``.
    ("fnmatch", r"fnmatch.translate('*.py')", "(?s:.*\\.py)\\z"),
    ("string", "hasattr(string, 'Template'), hasattr(string, 'Formatter')", (False, False)),
    (
        "unicodedata",
        "hasattr(unicodedata, 'numeric'), hasattr(unicodedata, 'east_asian_width'), "
        "hasattr(unicodedata, 'decomposition')",
        (False, False, False),
    ),
    # ``this.py`` keeps the Zen ROT13-encoded and decodes it on import, as CPython does.
    (
        "this",
        "this.s.splitlines()[0], len(this.s) > 100",
        ("Gur Mra bs Clguba, ol Gvz Crgref", True),
    ),
    (
        "token",
        "token.NAME, token.tok_name[token.NAME], token.ISEOF(token.ENDMARKER)",
        (1, "NAME", True),
    ),
]

#: ``(code, exception type, message fragment)`` — the sandbox's own failures and phase stubs.
ERROR_CASES: list[tuple[str, str, str]] = [
    (
        "import json\njson.dumps({'a': {1, 2}})",
        "TypeError",
        "Object of type set is not JSON serializable",
    ),
    ("import ast\nast.literal_eval('1 + 2')", "ValueError", "malformed node or string"),
    ("import tomllib\ntomllib.loads('=')", "TOMLDecodeError", "Invalid statement"),
    ("import os\nos.listdir('.')", "PermissionError", "Permission denied"),
    ("import os\nos.system", "AttributeError", "no attribute 'system'"),
    ("import typing\ntyping.get_args(typing.Optional[int])", "AttributeError", "no attribute"),
    ("import pydantic\npydantic.TypeAdapter(object)", "PydanticSchemaGenerationError", "Unable"),
    ("import os\nos.urandom(4)", "NotImplementedError", "phase P3"),
    ("import asyncio\nasyncio.run(1)", "TypeError", "a coroutine was expected, got 1"),
    ("import asyncio\nasyncio.shield", "AttributeError", "no attribute 'shield'"),
    ("import io\nio.open('x')", "PermissionError", "Permission denied"),
    ("import pathlib\npathlib.Path('x').exists()", "PermissionError", "Permission denied"),
    ("import socket", "ModuleNotFoundError", "No module named 'socket'"),
    ("import subprocess", "ModuleNotFoundError", "No module named 'subprocess'"),
    ("import threading", "ModuleNotFoundError", "No module named 'threading'"),
    ("import nosuchmodule", "ModuleNotFoundError", "No module named 'nosuchmodule'"),
    ("import math.nope", "ModuleNotFoundError", "No module named 'math.nope'; 'math' is not a"),
    ("import json.nope", "ModuleNotFoundError", "No module named 'json.nope'"),
]


def run_on_host(module: str, code: str) -> object:
    """Import the module the way a snippet would, then return the value of its last statement."""
    namespace: dict[str, object] = {"__builtins__": builtins}
    body = ast.parse(f"import {module}\n{code}").body
    last = body[-1]
    if not isinstance(last, ast.Expr):
        exec(compile(ast.Module(body=body, type_ignores=[]), "<host>", "exec"), namespace)
        return None
    exec(compile(ast.Module(body=body[:-1], type_ignores=[]), "<host>", "exec"), namespace)
    return eval(compile(ast.Expression(body=last.value), "<host>", "eval"), namespace)


@pytest.mark.parametrize(("module", "code"), CPYTHON_CASES)
def test_module_behaviour_matches_cpython(monty_run: RunMonty, module: str, code: str) -> None:
    expected = run_on_host(module, code)
    assert repr(monty_run(f"import {module}\n{code}")) == repr(expected)


@pytest.mark.parametrize(("module", "code", "expected"), SANDBOX_CASES)
def test_sandbox_only_answers(
    monty_run: RunMonty, module: str, code: str, expected: object
) -> None:
    assert repr(monty_run(f"import {module}\n{code}")) == repr(expected)


@pytest.mark.parametrize(("code", "exc_type", "message"), ERROR_CASES)
def test_module_errors(monty_run: RunMonty, code: str, exc_type: str, message: str) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run(code)
    assert exc_info.value.exc_type == exc_type, str(exc_info.value)
    assert message in str(exc_info.value), str(exc_info.value)


def test_every_registered_module_is_covered() -> None:
    """The behaviour table and the import table must not drift apart."""
    covered = {module for module, _ in CPYTHON_CASES}
    covered |= {module for module, _, _ in SANDBOX_CASES}
    covered |= {"_io", "builtins", "dataclasses", "html.entities"}
    covered |= {module for code, _, _ in ERROR_CASES for module in [code.split()[1]]}
    missing = sorted(set(BUILDERS) - covered - set(UNSUPPORTED))
    assert not missing, f"no behaviour case for {missing}"


def test_unsupported_modules_say_why() -> None:
    """A reference module this port leaves out explains itself instead of looking like a typo."""
    with Monty() as pool:
        for module in UNSUPPORTED:
            with pool.checkout() as session:
                with pytest.raises(MontyRuntimeError) as exc_info:
                    session.feed_run(f"import {module}")
                assert exc_info.value.exc_type == "ModuleNotFoundError", module
                assert "sandbox leaves it out" in str(exc_info.value), module


def test_star_import_binds_public_names(monty_run: RunMonty) -> None:
    """``from m import *`` binds every public name and leaves private ones alone."""
    assert monty_run("from math import *\nround(gcd(12, 18) + pi, 4)") == 9.1416
    assert monty_run("from string import *\ndigits") == "0123456789"
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("from math import *\n_something")
    assert exc_info.value.exc_type == "NameError"


def test_dotted_and_aliased_imports(monty_run: RunMonty) -> None:
    """``import os.path`` binds ``os`` with ``.path``, and ``import x as y`` binds ``y``."""
    assert monty_run("import os.path\nos.path.join('a', 'b')") == "a/b"
    assert monty_run("import math as m\nm.floor(1.5)") == 1
    with pytest.raises(MontyRuntimeError) as exc_info:
        monty_run("import math.nope")
    assert exc_info.value.exc_type == "ModuleNotFoundError"


def test_modules_are_cached_per_session(monty_run: RunMonty) -> None:
    """A module is created once per session, so module-level state persists across feeds."""
    assert monty_run("import random\nimport random\nrandom is random") is True
    assert (
        monty_run(
            "import random\nrandom.seed(1)\na = random.random()\n"
            "import random as r\nr.seed(1)\nb = random.random()\na == b"
        )
        is True
    )


def test_dataclasses_module_surface(monty_run: RunMonty) -> None:
    """``is_dataclass``, ``__dataclass_fields__`` and the ``Field`` objects a snippet reads."""
    code = """
from dataclasses import MISSING, Field, dataclass, field, is_dataclass


@dataclass
class Point:
    x: int
    y: str = 'hi'


class Plain:
    pass


item = Point.__dataclass_fields__['y']
(
    is_dataclass(Point),
    is_dataclass(Point(1)),
    is_dataclass(Plain),
    is_dataclass(5),
    list(Point.__dataclass_fields__),
    type(item).__name__,
    item.name,
    item.type is str,
    item.default,
    item.default_factory is MISSING,
    item.init,
    item.kw_only,
    MISSING is MISSING,
)
"""
    assert monty_run(code) == (
        True,
        True,
        False,
        False,
        ["x", "y"],
        "Field",
        "y",
        True,
        "hi",
        True,
        True,
        False,
        True,
    )


def test_dataclass_refuses_unsupported_options(monty_run: RunMonty) -> None:
    """Every option and ``field()`` argument outside ``eq``/``frozen`` names itself."""
    for code, message in (
        (
            "from dataclasses import dataclass\n@dataclass(order=True)\nclass C:\n    pass\n",
            "dataclass() does not yet support the order option",
        ),
        (
            "from dataclasses import field\nfield(init=False)",
            "field() does not yet support the init argument",
        ),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            monty_run(code)
        assert exc_info.value.exc_type == "NotImplementedError"
        assert str(exc_info.value) == f"NotImplementedError: {message}"
