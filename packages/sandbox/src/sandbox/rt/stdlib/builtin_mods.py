"""Sandbox-native ``sys``, ``io`` and ``typing`` modules.

Kept free of the host machine: ``sys`` reports the sandbox identity, ``io`` is the in-memory
stream layer over the virtual filesystem, and ``typing`` delegates to :mod:`sandbox.rt.typing_rt`.
"""

from __future__ import annotations

from typing import Any

from sandbox.rt import fs as vfs
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.stdlib._facade import SandboxModule, fn, klass, module, stamp_module

#: ``sys.maxsize``: the 64-bit ceiling on every host, as the reference pins it.
MAXSIZE = 2**63 - 1

#: ``sys.maxunicode``: the largest code point.
MAXUNICODE = 0x10FFFF

#: CPython release this port targets, so version-gated code reads what it expects.
PYTHON_VERSION = (3, 15, 3, "final", 0)

#: ``sys.hexversion``: the packed form of :data:`PYTHON_VERSION`.
HEXVERSION = (3 << 24) | (15 << 16) | (3 << 8) | 0xF0

#: ``sys.api_version``: CPython 3.15's C API version. There is no C API to load against.
API_VERSION = 1013

#: ``io.DEFAULT_BUFFER_SIZE``: CPython's value, which nothing here has to honour.
DEFAULT_BUFFER_SIZE = 8192


def _qualify(cls: type, module_name: str, qualname: str, name: str | None = None) -> type:
    """Name a native class the way the sandbox's own module does, never by this file's path."""
    cls.__module__ = module_name
    cls.__qualname__ = qualname
    cls.__name__ = qualname if name is None else name
    return cls


# -- named tuples -----------------------------------------------------------


class _Struct:
    """A CPython *structseq* such as ``sys.version_info``: fields, indexing, ``len``, its repr.

    Laid out with ``__slots__`` and kept free of any host-side type so ``sys.flags`` reaches
    sandbox code as data (ints, bools and strings) rather than as a live host object. A
    structseq is a tuple subclass, not a ``collections.namedtuple``, so it has none of that
    class's ``_``-prefixed helpers — ``sys.version_info._fields`` is an ``AttributeError``, as
    ``docs/limitations/sys.md`` and ``namedtuple__ops`` require.
    """

    __slots__ = ("_named", "_names", "_values")

    def __init__(self, named: str, fields: tuple[str, ...], values: tuple[Any, ...]) -> None:
        self._named = named
        self._names = tuple(fields)
        self._values = tuple(values)

    def __getattr__(self, name: str) -> Any:
        for field, value in zip(self._names, self._values, strict=True):
            if field == name:
                return value
        raise AttributeError(name)

    @property
    def n_fields(self) -> int:
        return len(self._names)

    @property
    def n_sequence_fields(self) -> int:
        return len(self._values)

    @property
    def n_unnamed_fields(self) -> int:
        return 0

    def __len__(self) -> int:
        return len(self._values)

    def __getitem__(self, index: Any) -> Any:
        return self._values[index]

    def __iter__(self) -> Any:
        return iter(self._values)

    def __eq__(self, other: Any) -> Any:
        if isinstance(other, _Struct):
            return self._named == other._named and self._values == other._values
        if isinstance(other, tuple):
            return self._values == other
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self._values)

    # A structseq inherits tuple's arithmetic, and the results are plain tuples.
    def __add__(self, other: Any) -> Any:
        return self._values + other

    def __radd__(self, other: Any) -> Any:
        return other + self._values

    def __mul__(self, other: Any) -> Any:
        return self._values * other

    def __rmul__(self, other: Any) -> Any:
        return other * self._values

    def __getnewargs__(self) -> tuple[Any, ...]:
        return (self._values,)

    def __repr__(self) -> str:
        pairs = ", ".join(
            f"{field}={value!r}" for field, value in zip(self._names, self._values, strict=True)
        )
        return f"{self._named}({pairs})"


def _struct_type(named: str) -> type:
    """One named-tuple type per snapshot, named as CPython names a structseq (``sys.flags``)."""
    return _qualify(type("_Struct", (_Struct,), {}), "sys", named.rsplit(".", 1)[-1])


_FLOAT_INFO = _struct_type("sys.float_info")(
    "sys.float_info",
    (
        "max",
        "max_exp",
        "max_10_exp",
        "min",
        "min_exp",
        "min_10_exp",
        "dig",
        "mant_dig",
        "epsilon",
        "radix",
        "rounds",
    ),
    (
        1.7976931348623157e308,
        1024,
        308,
        2.2250738585072014e-308,
        -1021,
        -307,
        15,
        53,
        2.220446049250313e-16,
        2,
        1,
    ),
)

_FLAGS = _struct_type("sys.flags")(
    "sys.flags",
    (
        "debug",
        "inspect",
        "interactive",
        "optimize",
        "dont_write_bytecode",
        "no_user_site",
        "no_site",
        "ignore_environment",
        "verbose",
        "bytes_warning",
        "quiet",
        "hash_randomization",
        "isolated",
        "dev_mode",
        "utf8_mode",
        "warn_default_encoding",
        "safe_path",
        "int_max_str_digits",
    ),
    (0, 0, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, False, 1, 0, False, 4300),
)


class _Stdout:
    """``sys.stdout``: opaque and method-less, so ``.write()`` and ``.flush()`` are absent."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<sys.stdout>"


class _Stderr:
    """``sys.stderr``: the same marker, naming the other stream."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "<sys.stderr>"


_qualify(_Stdout, "sys", "Stdout")
_qualify(_Stderr, "sys", "Stderr")


def _register_stream(interp: Any, cls: type) -> None:
    """Name a marker the way the reference does: ``type(sys.stdout)`` is ``_io.TextIOWrapper``."""
    interp.native_classes[cls] = klass(interp, "TextIOWrapper", cls, display="_io.TextIOWrapper")


# -- sys --------------------------------------------------------------------


def _register_structs(interp: Any, attrs: dict[str, Any]) -> None:
    """Name each structseq type the way CPython prints it: ``<class 'sys.version_info'>``."""
    for value in attrs.values():
        if isinstance(value, _Struct):
            cls = type(value)
            wrapper = klass(interp, value._named.rsplit(".", 1)[-1], cls, display=value._named)
            interp.native_classes[cls] = wrapper


def build_sys(interp: Any) -> SandboxModule:
    attrs: dict[str, Any] = {
        # Identity: the sandbox reports itself, never the host OS or interpreter. `platform` is
        # the reference's own string, so a snippet branching on it takes the same branch here.
        "platform": "monty",
        # The reference's own string, so the reference's vendored case files take Monty's branches
        # (`'Monty' in sys.version`) exactly as they do against Monty.
        "version": "3.15.3 (Monty)",
        "version_info": _struct_type("sys.version_info")(
            "sys.version_info",
            ("major", "minor", "micro", "releaselevel", "serial"),
            PYTHON_VERSION,
        ),
        "hexversion": HEXVERSION,
        "api_version": API_VERSION,
        # The reference's own attribution, which the sandbox reports in place of CPython's.
        "copyright": "Copyright (c) Pydantic Services Inc. 2026 to present",
        "builtin_module_names": _builtin_module_names(),
        # Only this port's own script name: a host directory never reaches argv[0].
        "argv": [getattr(interp, "script_name", "main.py")],
        "lazy_modules": set(),
        # Numeric and text limits of the values the sandbox actually stores.
        "maxsize": MAXSIZE,
        "maxunicode": MAXUNICODE,
        "byteorder": "little",
        "float_info": _FLOAT_INFO,
        "float_repr_style": "short",
        # No install tree, no bytecode cache and no ABI exists, so these report "unknown".
        "executable": "",
        "prefix": "",
        "exec_prefix": "",
        "base_prefix": "",
        "base_exec_prefix": "",
        "platlibdir": "lib",
        "abiflags": "",
        "dont_write_bytecode": True,
        "pycache_prefix": None,
        "flags": _FLAGS,
        # Streams: there is no standard input, and the writers are markers only.
        "stdin": None,
        "__stdin__": None,
        "stdout": _Stdout(),
        "stderr": _Stderr(),
        # Lowering-only, as the reference's test-hooks build exposes it, so a conformance fixture
        # can drive RecursionError deterministically.
        "setrecursionlimit": fn("setrecursionlimit", _setrecursionlimit(interp)),
    }
    _register_stream(interp, _Stdout)
    _register_stream(interp, _Stderr)
    built = module("sys", attrs)
    _register_structs(interp, attrs)
    # A copy of the session's module cache, taken as this module is built: later imports do not
    # update an earlier copy, and mutating it does not change the cache (docs/limitations/sys.md).
    cached = dict(interp._modules)
    cached["sys"] = built
    attrs["modules"] = cached
    return built


#: ``sys.builtin_module_names``: the reference's *native* modules
#: (``reff/crates/monty/test_cases/import__sys_monty.py``). The modules CPython itself writes in
#: Python — ``fnmatch``, ``difflib``, ``html``, ``string`` and the rest of the reference's
#: ``stdlib/Lib`` — are importable here but are not builtin, exactly as in Monty.
_NATIVE_MODULES = (
    "_io",
    "annotationlib",
    "ast",
    "asyncio",
    "base64",
    "binascii",
    "bisect",
    "builtins",
    "collections",
    "copy",
    "csv",
    "dataclasses",
    "datetime",
    "decimal",
    "errno",
    "functools",
    "hashlib",
    "itertools",
    "json",
    "math",
    "os",
    "os.path",
    "pathlib",
    "posixpath",
    "pydantic",
    "random",
    "re",
    "statistics",
    "sys",
    "time",
    "tomllib",
    "typing",
    "unicodedata",
)


def _builtin_module_names() -> tuple[str, ...]:
    """The native modules, plus ``gc`` when this build registers it, as a test build does."""
    from sandbox.rt.modules import available

    registered = set(available())
    names = [name for name in _NATIVE_MODULES if name in registered]
    if "gc" in registered:
        names.append("gc")
    return tuple(sorted(names))


def _setrecursionlimit(interp: Any) -> Any:
    """``sys.setrecursionlimit``: the reference's lowering-only hook (``modules/sys.rs``).

    Production Monty withholds the name; its ``test-hooks`` build exposes it so a conformance
    fixture can reach ``RecursionError`` without depending on the host's default. Only lowering is
    accepted, and the live ceiling is ``min`` of what is set here and the session's
    ``max_recursion_depth``, so a snippet still cannot widen the budget it was given.
    """

    def setrecursionlimit(limit: Any) -> None:
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("sys.setrecursionlimit() argument must be int")
            )
        if limit < 1:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"]("recursion limit must be greater or equal than 1")
            )
        current = interp.max_depth
        if limit > current:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](
                    "sys.setrecursionlimit: cannot raise above current limit "
                    f"{current} (sandbox only allows lowering)"
                )
            )
        interp.max_depth = limit

    return setrecursionlimit


# -- io: the in-memory streams ----------------------------------------------


class _UnsupportedOperation(OSError, ValueError):
    """``io.UnsupportedOperation``: an ``OSError`` and a ``ValueError``, as CPython defines it."""


def _closed(message: str = "I/O operation on closed file") -> MontyExit:
    return MontyExit(EXCEPTION_CLASSES["ValueError"](message))


def _type_name(value: Any) -> str:
    return type(value).__name__


def _sandbox_type_name(interp: Any, value: Any) -> str:
    """The bare class name CPython's own messages use, never the module-qualified one."""
    native = interp.native_classes.get(type(value))
    return native.name if native is not None else interp.type_name(value)


class _Stream:
    """The part of ``io.IOBase`` the two in-memory streams share."""

    __slots__ = ("_closed",)

    def _check_closed(self, *, trailing: bool = False) -> None:
        if self._closed:
            raise _closed(
                "I/O operation on closed file." if trailing else "I/O operation on closed file"
            )

    def close(self) -> None:
        self._closed = True

    def flush(self) -> None:
        """CPython's ``flush()`` on a closed in-memory stream is a no-op, not an error."""

    def readable(self) -> bool:
        return True

    def writable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    def __enter__(self) -> Any:
        self._check_closed()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        del exc_info
        self.close()

    def __repr__(self) -> str:
        name = type(self).__name__.lstrip("_")
        return f"<_io.{name} object at {id(self):#x}>"

    def __iter__(self) -> Any:
        return self

    def readline(self, size: Any = -1) -> Any:
        """The line reader each buffer supplies; declared here so ``__next__`` can delegate."""
        raise NotImplementedError

    def __next__(self) -> Any:
        line = self.readline()
        if not line:
            raise StopIteration
        return line

    @property
    def closed(self) -> bool:
        return self._closed


class _StringIO(_Stream):
    """``io.StringIO``: a text buffer with CPython's newline handling and no ``__dict__``."""

    __slots__ = ("_buffer", "_newline", "_pos")

    def __init__(self, initial_value: Any = "", newline: Any = "\n") -> None:
        if newline not in (None, "", "\n", "\r", "\r\n"):
            raise MontyExit(EXCEPTION_CLASSES["ValueError"](f"illegal newline value: {newline!r}"))
        self._newline = newline
        self._closed = False
        self._buffer = ""
        self._pos = 0
        if initial_value is not None:
            if not isinstance(initial_value, str):
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        f"initial_value must be str or None, not {_type_name(initial_value)}"
                    )
                )
            self.write(initial_value)
            self._pos = 0

    # Newline translation happens on the way in only, as CPython's StringIO does.
    def _translate(self, text: str) -> str:
        if self._newline is None:
            return text.replace("\r\n", "\n").replace("\r", "\n")
        if self._newline in ("", "\n"):
            return text
        return text.replace("\n", self._newline)

    def write(self, text: Any) -> int:
        self._check_closed()
        if not isinstance(text, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"string argument expected, got '{_type_name(text)}'"
                )
            )
        written = len(text)
        text = self._translate(text)
        pos = self._pos
        buffer = self._buffer
        if pos > len(buffer):
            buffer = buffer + "\0" * (pos - len(buffer))
        self._buffer = buffer[:pos] + text + buffer[pos + len(text) :]
        self._pos = pos + len(text)
        return written

    def writelines(self, lines: Any) -> None:
        self._check_closed()
        for line in lines:
            self.write(line)

    def read(self, size: Any = -1) -> str:
        self._check_closed()
        if size is None:
            size = -1
        if not isinstance(size, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(size)}'"
                )
            )
        if size < 0:
            chunk = self._buffer[self._pos :]
            self._pos = len(self._buffer)
        else:
            chunk = self._buffer[self._pos : self._pos + size]
            self._pos += len(chunk)
        return chunk

    def readline(self, size: Any = -1) -> str:
        self._check_closed()
        if size is None:
            size = -1
        if not isinstance(size, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(size)}'"
                )
            )
        end = len(self._buffer) if size < 0 else min(self._pos + size, len(self._buffer))
        stop = self._line_end(end)
        chunk = self._buffer[self._pos : stop]
        self._pos = stop
        return chunk

    def _line_end(self, end: int) -> int:
        newline = self._newline
        if newline is None:
            markers: tuple[str, ...] = ("\r\n", "\r", "\n")
        elif newline in ("", "\n"):
            markers = ("\n",)
        else:
            markers = (newline,)
        stop = end
        for marker in markers:
            index = self._buffer.find(marker, self._pos, stop)
            if index >= 0 and index + len(marker) <= stop:
                stop = index + len(marker)
        return stop

    def readlines(self, hint: Any = -1) -> list[str]:
        self._check_closed()
        lines: list[str] = []
        total = 0
        while True:
            line = self.readline()
            if not line:
                return lines
            lines.append(line)
            total += len(line)
            if hint is not None and hint > 0 and total >= hint:
                return lines

    def seek(self, pos: Any = 0, whence: Any = 0) -> int:
        self._check_closed()
        if not isinstance(pos, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(pos)}'"
                )
            )
        if whence == 0:
            target = pos
        elif whence in (1, 2) and pos == 0:
            target = self._pos if whence == 1 else len(self._buffer)
        elif whence in (1, 2):
            raise MontyExit(EXCEPTION_CLASSES["OSError"]("Can't do nonzero cur-relative seeks"))
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](f"Invalid whence ({whence}, should be 0, 1 or 2)")
            )
        if target < 0:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"](f"Negative seek position {target}"))
        self._pos = target
        return target

    def tell(self) -> int:
        self._check_closed()
        return self._pos

    def truncate(self, size: Any = None) -> int:
        self._check_closed()
        if size is None:
            size = self._pos
        if not isinstance(size, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(size)}'"
                )
            )
        if size < 0:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"](f"Negative size value {size}"))
        buffer = self._buffer
        if size > len(buffer):
            buffer = buffer + "\0" * (size - len(buffer))
        self._buffer = buffer[:size]
        return size

    def getvalue(self) -> str:
        self._check_closed(trailing=True)
        return self._buffer


class _BytesIO(_Stream):
    """``io.BytesIO``: a binary buffer over ``bytes``/``bytearray``, without ``getbuffer``."""

    __slots__ = ("_buffer", "_pos")

    def __init__(self, initial_bytes: Any = b"") -> None:
        self._closed = False
        self._buffer = b""
        self._pos = 0
        if initial_bytes is None:
            return
        if isinstance(initial_bytes, bytearray):
            self._buffer = bytes(initial_bytes)
        elif isinstance(initial_bytes, bytes):
            self._buffer = initial_bytes
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"a bytes-like object is required, not '{_type_name(initial_bytes)}'"
                )
            )

    def write(self, data: Any) -> int:
        self._check_closed()
        if isinstance(data, bytearray):
            data = bytes(data)
        elif not isinstance(data, bytes):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"a bytes-like object is required, not '{_type_name(data)}'"
                )
            )
        pos = self._pos
        buffer = self._buffer
        if pos > len(buffer):
            buffer = buffer + b"\0" * (pos - len(buffer))
        self._buffer = buffer[:pos] + data + buffer[pos + len(data) :]
        self._pos = pos + len(data)
        return len(data)

    def writelines(self, lines: Any) -> None:
        self._check_closed()
        for line in lines:
            self.write(line)

    def read(self, size: Any = -1) -> bytes:
        self._check_closed()
        if size is None:
            size = -1
        if not isinstance(size, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(size)}'"
                )
            )
        if size < 0:
            chunk = self._buffer[self._pos :]
            self._pos = len(self._buffer)
        else:
            chunk = self._buffer[self._pos : self._pos + size]
            self._pos += len(chunk)
        return chunk

    def readline(self, size: Any = -1) -> bytes:
        self._check_closed()
        if size is None:
            size = -1
        if not isinstance(size, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(size)}'"
                )
            )
        end = len(self._buffer) if size < 0 else min(self._pos + size, len(self._buffer))
        index = self._buffer.find(b"\n", self._pos, end)
        stop = index + 1 if index >= 0 else end
        chunk = self._buffer[self._pos : stop]
        self._pos = stop
        return chunk

    def readlines(self, hint: Any = -1) -> list[bytes]:
        self._check_closed()
        lines: list[bytes] = []
        total = 0
        while True:
            line = self.readline()
            if not line:
                return lines
            lines.append(line)
            total += len(line)
            if hint is not None and hint > 0 and total >= hint:
                return lines

    def seek(self, pos: Any = 0, whence: Any = 0) -> int:
        self._check_closed()
        if not isinstance(pos, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(pos)}'"
                )
            )
        if whence == 0:
            target = pos
        elif whence == 1:
            target = self._pos + pos
        elif whence == 2:
            target = len(self._buffer) + pos
        else:
            raise MontyExit(
                EXCEPTION_CLASSES["ValueError"](f"invalid whence ({whence}, should be 0, 1 or 2)")
            )
        if target < 0:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"](f"Negative seek position {target}"))
        self._pos = target
        return target

    def tell(self) -> int:
        self._check_closed()
        return self._pos

    def truncate(self, size: Any = None) -> int:
        self._check_closed()
        if size is None:
            size = self._pos
        if not isinstance(size, int):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"argument should be integer or None, not '{_type_name(size)}'"
                )
            )
        if size < 0:
            raise MontyExit(EXCEPTION_CLASSES["ValueError"](f"Negative size value {size}"))
        buffer = self._buffer
        if size > len(buffer):
            buffer = buffer + b"\0" * (size - len(buffer))
        self._buffer = buffer[:size]
        return size

    def getvalue(self) -> bytes:
        self._check_closed(trailing=True)
        return self._buffer


_qualify(_StringIO, "_io", "StringIO", "_io.StringIO")
_qualify(_BytesIO, "_io", "BytesIO", "_io.BytesIO")
_qualify(_UnsupportedOperation, "io", "UnsupportedOperation")


def _refusing_stream(name: str) -> Any:
    """A stream class that refuses to be constructed directly, as ``open.md`` documents."""

    def __init__(self: Any, *args: Any, **kwargs: Any) -> None:
        del self, args, kwargs
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"cannot create '_io.{name}' instances"))

    return __init__


class _TextIOWrapper(vfs.FileObject):
    """``open()``'s text stream: the type of a text file, and never built by hand."""

    __slots__ = ()
    __init__ = _refusing_stream("TextIOWrapper")


class _BufferedReader(vfs.FileObject):
    """``open()``'s binary read stream."""

    __slots__ = ()
    __init__ = _refusing_stream("BufferedReader")


class _BufferedWriter(vfs.FileObject):
    """``open()``'s binary write stream."""

    __slots__ = ()
    __init__ = _refusing_stream("BufferedWriter")


class _BufferedRandom(vfs.FileObject):
    """Present so ``isinstance`` checks resolve; no mode produces one."""

    __slots__ = ()
    __init__ = _refusing_stream("BufferedRandom")


_qualify(_TextIOWrapper, "_io", "TextIOWrapper")
_qualify(_BufferedReader, "_io", "BufferedReader")
_qualify(_BufferedWriter, "_io", "BufferedWriter")
_qualify(_BufferedRandom, "_io", "BufferedRandom")


def build_io(interp: Any) -> SandboxModule:
    attrs = _io_attrs(interp)
    attrs.update({"SEEK_SET": 0, "SEEK_CUR": 1, "SEEK_END": 2})
    # ``io`` re-exports its functions from ``_io``, so CPython reports them under ``_io``.
    stamp_module("_io", attrs)
    return module("io", attrs)


def build_under_io(interp: Any) -> SandboxModule:
    return module("_io", _io_attrs(interp))


def _io_attrs(interp: Any) -> dict[str, Any]:
    """The native half of ``io``; ``io`` adds the ``SEEK_*`` constants over this set."""
    return {
        "StringIO": klass(interp, "StringIO", _StringIO),
        "BytesIO": klass(interp, "BytesIO", _BytesIO),
        "TextIOWrapper": klass(interp, "_io.TextIOWrapper", _TextIOWrapper),
        "BufferedReader": klass(interp, "_io.BufferedReader", _BufferedReader),
        "BufferedWriter": klass(interp, "_io.BufferedWriter", _BufferedWriter),
        "BufferedRandom": klass(interp, "_io.BufferedRandom", _BufferedRandom),
        "UnsupportedOperation": klass(interp, "UnsupportedOperation", vfs.UnsupportedOperation),
        "BlockingIOError": EXCEPTION_CLASSES["BlockingIOError"],
        "DEFAULT_BUFFER_SIZE": DEFAULT_BUFFER_SIZE,
        "open": fn("open", _open(interp)),
        "open_code": fn("open_code", _open_code(interp)),
        "text_encoding": fn("text_encoding", _text_encoding),
    }


#: Which stream class ``open()`` builds for each shape of file: text, binary read, binary write.
_STREAM_CLASSES = {
    "read": _TextIOWrapper,
    "binary": _BufferedReader,
    "binary_write": _BufferedWriter,
}


def _open(interp: Any) -> Any:
    """``open()`` as ``io`` exposes it; the matrix lives in the filesystem layer."""

    def open_(
        file: Any,
        mode: Any = "r",
        buffering: Any = -1,
        encoding: Any = None,
        errors: Any = None,
        newline: Any = None,
        closefd: Any = True,
        opener: Any = None,
    ) -> Any:
        return vfs.open_file(
            interp,
            file,
            mode,
            buffering,
            encoding,
            errors,
            newline,
            closefd,
            opener,
            classes=_STREAM_CLASSES,
        )

    return open_


def _open_code(interp: Any) -> Any:
    def open_code_(path: Any, *, encoding: Any = None) -> Any:
        return vfs.open_code(interp, path, encoding=encoding, classes=_STREAM_CLASSES)

    return open_code_


def _text_encoding(encoding: Any = None, stacklevel: Any = 1) -> str:
    """``io.text_encoding``: every text stream here is UTF-8, so there is nothing to pick."""
    del stacklevel
    if encoding is not None and not isinstance(encoding, str):
        raise MontyExit(
            EXCEPTION_CLASSES["TypeError"](
                f"text_encoding() argument must be str or None, not {_type_name(encoding)}"
            )
        )
    return encoding or "utf-8"


def build_typing(interp: Any) -> SandboxModule:
    """``typing``: the forms, aliases, unions and ``get_type_hints``."""
    from sandbox.rt import typing_rt

    attrs = typing_rt.build_typing(interp)
    attrs["Union"] = interp.native_classes[typing_rt._Union]
    attrs["ForwardRef"] = interp.native_classes[typing_rt._ForwardRef]
    attrs["TypeVar"] = interp.native_classes[typing_rt._TypeVarForm]
    attrs["cast"] = fn("cast", typing_rt.cast)
    attrs["assert_type"] = fn("assert_type", typing_rt.assert_type)
    attrs["assert_never"] = fn("assert_never", typing_rt.assert_never)
    attrs["get_type_hints"] = fn("get_type_hints", typing_rt.get_type_hints)
    return module("typing", attrs)


def build_annotationlib(interp: Any) -> SandboxModule:
    """``annotationlib``: ``Format``, ``ForwardRef`` and ``get_annotations``."""
    from sandbox.rt import typing_rt

    _qualify(typing_rt._Format, "annotationlib", "Format")
    _qualify(typing_rt._ForwardRef, "annotationlib", "ForwardRef")
    attrs = typing_rt.build_annotationlib(interp)
    for name, cls in (("Format", typing_rt._Format), ("ForwardRef", typing_rt._ForwardRef)):
        wrapper = interp.native_classes.get(cls) or klass(
            interp, name, cls, display=f"annotationlib.{name}"
        )
        wrapper.display = f"annotationlib.{name}"
        attrs[name] = wrapper
    attrs["get_annotations"] = fn("get_annotations", typing_rt.get_annotations)
    return module("annotationlib", attrs)


def build_builtins_module(interp: Any) -> SandboxModule:
    return module("builtins", dict(interp.builtins))
