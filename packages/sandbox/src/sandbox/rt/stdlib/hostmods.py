"""Machine-level modules: ``sys``, ``os``, ``pathlib``, ``io``, ``typing`` and ``asyncio``.

This file is the sandbox's outer boundary, so every name here answers one of three ways and
nothing else:

* a value the sandbox owns — the ``sys`` constants, ``io``'s in-memory streams, ``typing``'s inert
  markers — computed from plain ints, strings and sandbox objects, so no host object, handle, path
  or environment value reaches sandbox code;
* a phase stub that refuses by *name*: everything needing a real file, directory or process raises
  ``NotImplementedError`` naming phase P3 (virtual mounts), and everything needing the event loop
  raises one naming phase P4;
* an absence: a name the reference's ``docs/limitations/`` records as not implemented is simply not
  in the module, so it raises ``AttributeError`` exactly as Monty's does.

The reference is the contract: ``reff/crates/monty/src/modules/`` (``sys``, ``os``, ``os_path``,
``pathlib``, ``_io``, ``typing``) with ``reff/docs/limitations/`` for ``sys``, ``os``, ``io``,
``open``, ``pathlib``, ``typing``, ``asyncio`` and ``modules``. The only host code left is
``posixpath``'s pure string algebra, which is CPython's own and what Monty vendors; nothing here
touches a file, a directory, a process or the host environment.
"""

from __future__ import annotations

import posixpath
from typing import Any

from sandbox.rt import fs as vfs
from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.stdlib._facade import SandboxModule, expose, fn, klass, module, stamp_module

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


# -- refusals ---------------------------------------------------------------


def _refuse(name: str, phase: str, what: str) -> Any:
    """A callable that refuses, by name, with the phase that will implement it."""

    def stub(*args: Any, **kwargs: Any) -> Any:
        del args, kwargs
        raise MontyExit(
            EXCEPTION_CLASSES["NotImplementedError"](f"{name}() {what}, added in phase {phase}")
        )

    return stub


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


# -- os ---------------------------------------------------------------------

#: ``os`` calls the reference answers through its mount table (``docs/limitations/os.md``).
_OS_MOUNT_CALLS = (
    "listdir",
    "scandir",
    "walk",
    "stat",
    "mkdir",
    "makedirs",
    "remove",
    "unlink",
    "rmdir",
    "rename",
    "replace",
    "chdir",
    "getcwd",
    "getcwdb",
    "urandom",
)


# -- scandir ----------------------------------------------------------------


def _dir_entry_option(name: str, args: tuple[Any, ...], kwargs: dict[str, Any]) -> bool:
    """``DirEntry``'s ``follow_symlinks``: keyword-only, as the reference's clinic parses it."""
    if args:
        raise EXCEPTION_CLASSES["TypeError"](f"{name}() takes no positional arguments")
    for key in kwargs:
        if key != "follow_symlinks":
            raise EXCEPTION_CLASSES["TypeError"](
                f"{name}() got an unexpected keyword argument {key!r}"
            )
    return bool(kwargs.get("follow_symlinks", True))


class _DirEntry:
    """``os.DirEntry``: one entry of a scan, answering from it (``docs/limitations/os.md``).

    ``is_dir``, ``is_file`` and ``is_symlink`` never reach the filesystem again; ``stat`` does.
    ``inode()`` is not implemented, so the name is absent rather than answering a made-up number.
    """

    __slots__ = ("_fs", "_is_dir", "_is_file", "_is_symlink", "_name", "_path")

    def __init__(
        self, filesystem: Any, path: str, name: str, kind: tuple[bool, bool, bool]
    ) -> None:
        self._fs = filesystem
        self._path = path
        self._name = name
        self._is_dir, self._is_file, self._is_symlink = kind

    @property
    def name(self) -> str:
        return self._name

    @property
    def path(self) -> str:
        return self._path

    @property
    def spelling(self) -> str:
        """The path text, for this port's own path algebra (``Path(entry)``, ``os.fspath``)."""
        return self._path

    def is_dir(self, *args: Any, **kwargs: Any) -> bool:
        follow = _dir_entry_option("is_dir", args, kwargs)
        return self._is_dir and (follow or not self._is_symlink)

    def is_file(self, *args: Any, **kwargs: Any) -> bool:
        follow = _dir_entry_option("is_file", args, kwargs)
        return self._is_file and (follow or not self._is_symlink)

    def is_symlink(self) -> bool:
        return self._is_symlink

    def is_junction(self) -> bool:
        return False

    def stat(self, *args: Any, **kwargs: Any) -> Any:
        follow = _dir_entry_option("stat", args, kwargs)
        if not follow and self._is_symlink:
            raise EXCEPTION_CLASSES["NotImplementedError"](
                "stat: follow_symlinks unavailable on this platform"
            )
        return _stat_result(self._fs.stat(self._path))

    def __fspath__(self) -> str:
        return self._path

    def __repr__(self) -> str:
        return f"<DirEntry {self._name!r}>"


class _ScandirIterator:
    """``os.scandir``'s iterator: the listing read at the call, walked once, closable."""

    __slots__ = ("_entries", "_position")

    def __init__(self, entries: list[Any]) -> None:
        self._entries = entries
        self._position = 0

    def __iter__(self) -> Any:
        return self

    def __next__(self) -> Any:
        if self._position >= len(self._entries):
            raise StopIteration
        entry = self._entries[self._position]
        self._position += 1
        return entry

    def close(self) -> None:
        self._position = len(self._entries)

    def __enter__(self) -> Any:
        return self

    def __exit__(self, *_exc_info: Any) -> bool:
        self.close()
        return False

    def __repr__(self) -> str:
        return f"<posix.ScandirIterator object at {hex(id(self))}>"


def _scandir_argument(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    """``os.scandir``'s one argument, with CPython's own two argument errors."""
    for key in kwargs:
        if key != "path":
            raise EXCEPTION_CLASSES["TypeError"](
                f"scandir() got an unexpected keyword argument {key!r}"
            )
    given = len(args) + len(kwargs)
    if given > 1:
        raise EXCEPTION_CLASSES["TypeError"](f"scandir() takes at most 1 argument ({given} given)")
    if args:
        return args[0]
    return kwargs.get("path")


def _scandir_path(value: Any) -> str:
    """``os.scandir``'s path: CPython's accepted types, minus ``bytes``, plus an fd refusal."""
    if value is None:
        return "."
    if isinstance(value, bool | int):
        raise EXCEPTION_CLASSES["OSError"](9, "Bad file descriptor")
    if isinstance(value, bytes):
        raise EXCEPTION_CLASSES["TypeError"](
            "scandir: path should be string, os.PathLike, integer or None, not bytes"
        )
    try:
        return _fspath(value)
    except MontyExit:
        raise EXCEPTION_CLASSES["TypeError"](
            "scandir: path should be string, bytes, os.PathLike, integer or None, not "
            f"{_type_name(value)}"
        ) from None


def _scandir(interp: Any, filesystem: Any, spelled: str) -> Any:
    """One depth-one scan, answered by an iterator of ``DirEntry``s that need no further calls."""
    if not spelled:
        raise EXCEPTION_CLASSES["FileNotFoundError"](2, "No such file or directory: ''")
    entries: list[Any] = []
    for relative, is_dir, is_file, is_symlink in filesystem.scan(spelled, max_depth=1):
        if not relative:
            continue
        entries.append(
            _DirEntry(
                filesystem,
                _walk_join(spelled, relative, False),
                relative,
                (is_dir, is_file, is_symlink),
            )
        )
    return _ScandirIterator(entries)


def build_os(interp: Any) -> SandboxModule:
    """:func:`os` over the session's virtual filesystem; nothing here can reach the host disk."""

    klass(interp, "DirEntry", _DirEntry, display="posix.DirEntry")
    interp.mark_readonly(_DirEntry)
    klass(interp, "ScandirIterator", _ScandirIterator, display="posix.ScandirIterator")

    def filesystem() -> Any:
        return vfs.session_fs(interp)

    def listdir(path: Any = ".") -> list[str]:
        return filesystem().iterdir(path)

    def stat(path: Any, *, follow_symlinks: Any = True, dir_fd: Any = None) -> Any:
        del dir_fd
        if not follow_symlinks:
            raise MontyExit(
                EXCEPTION_CLASSES["NotImplementedError"](
                    "stat: follow_symlinks unavailable on this platform"
                )
            )
        return _stat_result(filesystem().stat(path))

    def mkdir(path: Any, mode: Any = 0o777, *, dir_fd: Any = None) -> None:
        del mode, dir_fd
        filesystem().mkdir(path)

    def makedirs(name: Any, mode: Any = 0o777, exist_ok: Any = False) -> None:
        del mode
        filesystem().mkdir(name, parents=True, exist_ok=bool(exist_ok))

    def remove(path: Any, *, dir_fd: Any = None) -> None:
        del dir_fd
        filesystem().unlink(path)

    def rmdir(path: Any, *, dir_fd: Any = None) -> None:
        del dir_fd
        filesystem().rmdir(path)

    def rename(src: Any, dst: Any, *, src_dir_fd: Any = None, dst_dir_fd: Any = None) -> None:
        del src_dir_fd, dst_dir_fd
        filesystem().rename(src, dst)

    def chdir(path: Any) -> None:
        filesystem().chdir(path)

    def scandir(*args: Any, **kwargs: Any) -> Any:
        return _scandir(interp, filesystem(), _scandir_path(_scandir_argument(args, kwargs)))

    def walk(top: Any, topdown: Any = True, onerror: Any = None, followlinks: Any = False) -> Any:
        return _start_walk(
            interp,
            filesystem(),
            _walk_top(top),
            topdown=bool(topdown),
            onerror=onerror,
            followlinks=bool(followlinks),
        )

    # CPython's binding error text spells the function this way, not as this closure.
    walk.__qualname__ = "walk"

    attrs: dict[str, Any] = {
        "path": _path_alias(interp),
        # POSIX constants on every host: the sandbox's path model is POSIX-only.
        "sep": "/",
        "altsep": None,
        "pathsep": ":",
        "linesep": "\n",
        "curdir": ".",
        "pardir": "..",
        "extsep": ".",
        "devnull": "/dev/null",
        # POSIX's default executable search path, which the sandbox never walks.
        "defpath": "/bin:/usr/bin",
        "name": "posix",
        # A plain dict copy of the session's environment, not an `_Environ`: mutating it goes
        # nowhere, and the host is not asked again after the import (docs/limitations/os.md).
        "environ": dict(session_environ(interp)),
        "fspath": fn("fspath", _fspath),
        "getenv": fn("getenv", lambda name, default=None: _getenv(interp, name, default)),
        "getcwd": fn("getcwd", lambda: filesystem().getcwd()),
        "getcwdb": fn("getcwdb", lambda: filesystem().getcwd().encode()),
        "listdir": fn("listdir", listdir),
        "scandir": fn("scandir", scandir),
        "stat": fn("stat", stat),
        "mkdir": fn("mkdir", mkdir),
        "makedirs": fn("makedirs", makedirs),
        "remove": fn("remove", remove),
        "unlink": fn("unlink", remove),
        "rmdir": fn("rmdir", rmdir),
        "rename": fn("rename", rename),
        "replace": fn("replace", rename),
        "chdir": fn("chdir", chdir),
        "walk": fn("walk", walk),
        # Host entropy is still a grant this port does not take, so the call names its phase.
        "urandom": fn("urandom", _refuse("urandom", "P3", "needs host entropy")),
    }
    return module("os", attrs)


def _stat_result(report: Any) -> _Struct:
    """The sandbox's ``StatResult``: the ten fields, printed as Monty prints them."""
    return _struct_type("StatResult")("StatResult", vfs.STAT_FIELDS, report.values())


def _walk_top(top: Any) -> str:
    """``os.walk``'s ``top``: a ``str`` or the sandbox's path type, never ``bytes``."""
    if isinstance(top, bytes):
        raise EXCEPTION_CLASSES["TypeError"]("expected str or os.PathLike object, not bytes")
    return _fspath(top)


def _start_walk(
    interp: Any,
    filesystem: Any,
    top: str,
    *,
    topdown: bool,
    onerror: Any,
    followlinks: bool,
    path_type: Any = None,
) -> Any:
    """``os.walk()`` / ``Path.walk()``: one full scan of ``top``, answered by an iterator.

    The scan happens here, so a bad ``top`` type raises at the call as the reference's does, and a
    scan the host refused is held for the first step, where ``onerror`` can absorb it.
    """
    entries: Any = []
    error: BaseException | None = None
    if top:
        try:
            entries = filesystem.scan(top)
        except Exception as failure:  # the reference defers every scan failure
            error = failure
    else:
        error = EXCEPTION_CLASSES["FileNotFoundError"](2, "No such file or directory: ''")
    return _WalkIterator(
        interp,
        entries,
        top=top,
        topdown=topdown,
        onerror=onerror,
        followlinks=followlinks,
        path_type=path_type,
        error=error,
    )


def _walk_entries(entries: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """One scan as a parent -> children map and a path -> kind map, both keyed by tree path."""
    children: dict[str, Any] = {}
    kinds: dict[str, Any] = {}
    for relative, is_dir, is_file, is_symlink in entries:
        kinds[relative] = (is_dir, is_file, is_symlink)
        if relative:
            head, _sep, name = relative.rpartition("/")
            children.setdefault(head, []).append((name, is_dir, is_file, is_symlink))
    return children, kinds


def _walk_child(relative: str, name: str) -> str | None:
    """A ``dirnames`` entry below ``relative``, normalized lexically; ``None`` leaves the tree."""
    if name.startswith("/"):
        return None
    pieces = relative.split("/") if relative else []
    for piece in name.split("/"):
        if piece in ("", "."):
            continue
        if piece == "..":
            if not pieces:
                return None
            pieces.pop()
            continue
        pieces.append(piece)
    return "/".join(pieces)


def _walk_join(spelled: str, name: str, path_flavor: bool) -> str:
    """A subdirectory as the walk spells it: ``Path`` joining, or ``os.path.join``.

    ``pathlib`` drops ``.`` parts, so a ``dirnames`` entry spelled ``./sub`` is yielded as
    ``sub``, while ``..`` survives in the spelling and is only normalized for the lookup.
    """
    if path_flavor:
        return _path_join(
            [spelled, *(piece for piece in name.split("/") if piece not in ("", "."))]
        )
    return f"{spelled.rstrip('/')}/{name}" if spelled else name


def _unlistable_error(kind: Any, spelled: str) -> BaseException:
    """The error listing an entry that is not a directory raises, as ``os.scandir`` words it."""
    is_dir, is_file, is_symlink = kind
    if is_symlink and not is_dir and not is_file:
        return EXCEPTION_CLASSES["FileNotFoundError"](2, f"No such file or directory: {spelled!r}")
    return EXCEPTION_CLASSES["NotADirectoryError"](20, f"Not a directory: {spelled!r}")


#: What :meth:`_WalkIterator._step` answers once the walk is over.
_WALK_DONE = object()


class _WalkIterator:
    """``os.walk()`` / ``Path.walk()``: CPython's walk loop run over one prefetched scan.

    Every directory under ``top`` was read when the walk started, so iteration only walks that
    snapshot: files created or removed while iterating are not seen. A top-down walk keeps the
    ``dirnames`` list it yielded and reads it back on the next step, so pruning it
    (``dirnames.remove(...)``, ``dirnames.clear()``) skips subdirectories, and a name added to it
    is looked up in the snapshot normalized.
    """

    __slots__ = (
        "_children",
        "_error",
        "_followlinks",
        "_interp",
        "_kinds",
        "_onerror",
        "_path_type",
        "_pending",
        "_running",
        "_stack",
        "_topdown",
    )

    def __init__(
        self,
        interp: Any,
        entries: Any,
        *,
        top: str,
        topdown: bool,
        onerror: Any,
        followlinks: bool,
        path_type: Any,
        error: BaseException | None,
    ) -> None:
        self._interp = interp
        self._topdown = topdown
        self._onerror = onerror
        self._followlinks = followlinks
        self._path_type = path_type
        self._error = error
        self._pending: tuple[str, str, list[str]] | None = None
        self._running = False
        self._children, self._kinds = _walk_entries(entries)
        self._stack: list[tuple[Any, ...]] = [] if error is not None else [("visit", "", top)]

    def __iter__(self) -> Any:
        return self

    def __repr__(self) -> str:
        qualname = "walk" if self._path_type is None else "Path.walk"
        return f"<generator object {qualname} at {hex(id(self))}>"

    def __next__(self) -> Any:
        if self._running:
            raise EXCEPTION_CLASSES["ValueError"]("generator already executing")
        self._running = True
        try:
            result = self._step()
        except BaseException:
            # An exception escaping a generator ends it, so a caught one must not leave
            # directories for a later `next()`.
            self._stack.clear()
            self._pending = None
            raise
        finally:
            self._running = False
        if result is _WALK_DONE:
            raise StopIteration
        return result

    def _step(self) -> Any:
        while True:
            if self._pending is not None:
                pending, self._pending = self._pending, None
                self._descend(pending)
            if self._error is not None:
                error, self._error = self._error, None
                self._report(error)
                continue
            if not self._stack:
                return _WALK_DONE
            step = self._stack.pop()
            if step[0] == "yield":
                return self._yielded(step[1], step[2], step[3])
            _kind, relative, spelled = step
            if relative is None or relative not in self._kinds:
                self._report(
                    EXCEPTION_CLASSES["FileNotFoundError"](
                        2, f"No such file or directory: {spelled!r}"
                    )
                )
                continue
            kind = self._kinds[relative]
            if not kind[0]:
                self._report(_unlistable_error(kind, spelled))
                continue
            dirnames: list[str] = []
            filenames: list[str] = []
            descend: list[str] = []
            for name, is_dir, _is_file, is_symlink in self._children.get(relative, ()):
                # `Path.walk` without `follow_symlinks` lists links to directories as files.
                as_directory = is_dir and not (
                    self._path_type is not None and not self._followlinks and is_symlink
                )
                if as_directory:
                    dirnames.append(name)
                    if not self._topdown and (self._followlinks or not is_symlink):
                        descend.append(name)
                else:
                    filenames.append(name)
            if self._topdown:
                self._pending = (relative, spelled, dirnames)
                return self._yielded(spelled, dirnames, filenames)
            # Bottom-up: yield this directory once its subdirectories are done.
            self._stack.append(("yield", spelled, dirnames, filenames))
            for name in reversed(descend):
                self._stack.append(
                    (
                        "visit",
                        _walk_child(relative, name),
                        _walk_join(spelled, name, self._path_type is not None),
                    )
                )

    def _descend(self, pending: tuple[str, str, list[str]]) -> None:
        """Queues the subdirectories still named in the ``dirnames`` a top-down step yielded."""
        relative, spelled, dirnames = pending
        names: list[str] = []
        for item in dirnames:
            if not isinstance(item, str):
                raise EXCEPTION_CLASSES["TypeError"](
                    "can only concatenate str (not "
                    f'"{_sandbox_type_name(self._interp, item)}") to str'
                )
            names.append(item)
        for name in reversed(names):
            child = _walk_child(relative, name)
            kind = self._kinds.get(child) if child is not None else None
            if kind is not None and kind[2] and not self._followlinks:
                continue
            self._stack.append(
                ("visit", child, _walk_join(spelled, name, self._path_type is not None))
            )

    def _yielded(self, spelled: str, dirnames: list[str], filenames: list[str]) -> Any:
        directory = spelled if self._path_type is None else self._path_type(spelled)
        return (directory, dirnames, filenames)

    def _report(self, error: BaseException) -> None:
        """Hands one listing error to ``onerror``, or drops it when the walk has none."""
        if self._onerror is not None:
            self._interp.call(self._onerror, (error,), {}, None)


_qualify(_WalkIterator, "builtins", "generator")


# -- glob -------------------------------------------------------------------


def _glob_magic(part: str) -> bool:
    """Whether a pattern part has a wildcard, as ``glob.magic_check`` asks."""
    return any(char in part for char in "*?[")


def _glob_special(part: str) -> bool:
    """The parts never matched against names: a trailing slash's ``''``, and ``.``/``..``."""
    return part in ("", ".", "..")


def _glob_fold(char: str) -> str:
    """Single-character lowercase, as ``re.IGNORECASE`` compares."""
    lowered = char.lower()
    return lowered[:1] or char


def _glob_class(pattern: str, start: int) -> tuple[Any, int] | None:
    """Parses a ``[...]`` class whose body starts at ``start``: ``(token, index after)``."""
    end = start
    if pattern[end : end + 1] == "!":
        end += 1
    if pattern[end : end + 1] == "]":
        end += 1
    while end < len(pattern) and pattern[end] != "]":
        end += 1
    if end >= len(pattern):
        return None
    body = pattern[start:end]
    negated = body.startswith("!")
    if negated:
        body = body[1:]
    items: list[tuple[str, str]] = []
    index = 0
    while index < len(body):
        if body[index + 1 : index + 2] == "-" and index + 2 < len(body):
            items.append((body[index], body[index + 2]))
            index += 3
        else:
            items.append((body[index], body[index]))
            index += 1
    return ("class", negated, items), end + 1


class _SegmentPattern:
    """One path segment's ``fnmatch`` pattern: ``*``, ``?`` and ``[...]`` classes.

    ``*`` backtracks, so matching costs at most pattern length x name length. A leading dot is
    matched like any other character, as ``pathlib``'s default scheme does.
    """

    __slots__ = ("case_sensitive", "tokens")

    def __init__(self, pattern: str, case_sensitive: bool) -> None:
        self.case_sensitive = case_sensitive
        self.tokens: list[Any] = []
        index = 0
        while index < len(pattern):
            char = pattern[index]
            index += 1
            if char == "*":
                if not self.tokens or self.tokens[-1][0] != "star":
                    self.tokens.append(("star",))
            elif char == "?":
                self.tokens.append(("any",))
            elif char == "[":
                parsed = _glob_class(pattern, index)
                if parsed is None:
                    self.tokens.append(("char", "["))
                else:
                    token, index = parsed
                    self.tokens.append(token)
            else:
                self.tokens.append(("char", char))

    def matches(self, name: str) -> bool:
        position = 0
        text = 0
        star: tuple[int, int] | None = None
        while text < len(name):
            char = name[text]
            token = self.tokens[position] if position < len(self.tokens) else None
            if token is not None and token[0] == "star":
                star = (position, text)
                position += 1
            elif token is not None and self._accepts(token, char):
                position += 1
                text += 1
            elif star is not None:
                star_position, star_text = star
                position = star_position + 1
                text = star_text + 1
                star = (star_position, text)
            else:
                return False
        return all(token[0] == "star" for token in self.tokens[position:])

    def _accepts(self, token: Any, char: str) -> bool:
        kind = token[0]
        if kind == "any":
            return True
        if kind == "char":
            expected = token[1]
            if expected == char:
                return True
            return not self.case_sensitive and _glob_fold(expected) == _glob_fold(char)
        _tag, negated, items = token
        folded = char if self.case_sensitive else _glob_fold(char)
        hit = False
        for low, high in items:
            if not self.case_sensitive:
                low, high = _glob_fold(low), _glob_fold(high)
            if low <= folded <= high:
                hit = True
                break
        return hit != negated


def _glob_pattern(pattern: Any) -> str:
    """``Path.glob``'s pattern text, with CPython's own two refusal wordings."""
    if isinstance(pattern, _PathBase):
        return pattern.spelling
    if isinstance(pattern, str):
        return pattern
    if isinstance(pattern, bytes):
        raise EXCEPTION_CLASSES["TypeError"]("a bytes-like object is required, not 'str'")
    raise EXCEPTION_CLASSES["TypeError"](
        "_path_splitroot_ex: path should be string, bytes or os.PathLike, not "
        f"{_type_name(pattern)}"
    )


def _glob_parts(pattern: str) -> list[str]:
    """The pattern's parts: empty and ``.`` parts dropped, a trailing ``/`` kept as ``''``."""
    if pattern.startswith("/"):
        raise EXCEPTION_CLASSES["NotImplementedError"]("Non-relative patterns are unsupported")
    parts = [part for part in pattern.split("/") if part and part != "."]
    if not parts:
        raise EXCEPTION_CLASSES["ValueError"](f"Unacceptable pattern: {pattern!r}")
    if pattern.endswith("/"):
        parts.append("")
    return parts


def _glob_prefix(parts: list[str], case_sensitive: bool | None) -> tuple[str, list[str]]:
    """The leading literal parts, joined, and the parts after them (the scan root's tail)."""
    prefix = ""
    index = 0
    while index < len(parts):
        part = parts[index]
        if part == "**" or not (
            _glob_special(part) or (case_sensitive is None and not _glob_magic(part))
        ):
            break
        prefix += ("/" if prefix or not part else "") + part
        index += 1
    return prefix, parts[index:]


def _glob_compile(parts: list[str], case_sensitive: bool | None) -> list[Any]:
    """What each pattern part does, as CPython's ``_GlobberBase`` selector does it."""
    # An explicit `case_sensitive` makes CPython list even literal parts.
    pedantic = case_sensitive is not None
    sensitive = True if case_sensitive is None else case_sensitive
    steps: list[Any] = [None] * (len(parts) + 1)
    index = 0
    while True:
        if index >= len(parts):
            steps[index] = ("exists",)
            break
        part = parts[index]
        if part == "**":
            following = index + 1
            while following < len(parts) and parts[following] == "**":
                following += 1
            steps[index] = ("recursive", following)
        elif _glob_special(part):
            steps[index] = ("special", index, index + 1)
        elif not pedantic and not _glob_magic(part):
            joined = part
            following = index + 1
            while following < len(parts) and not _glob_magic(parts[following]):
                joined += "/" + parts[following]
                following += 1
            if following < len(parts):
                joined += "/"
            steps[index] = ("literal", joined, following)
        else:
            matcher = None if part == "*" else _SegmentPattern(part, bool(sensitive))
            steps[index] = ("wildcard", matcher, index + 1)
        index = steps[index][-1]
    return steps


def _glob_normalize(path: str) -> str | None:
    """A selector path lexically normalized; ``None`` when a ``..`` climbs above the root."""
    if path and not any(part in ("", ".", "..") for part in path.split("/")):
        return path
    pieces: list[str] = []
    for part in path.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if not pieces:
                return None
            pieces.pop()
            continue
        pieces.append(part)
    return "/".join(pieces)


def _glob_join(directory: str, name: str) -> str:
    return (
        f"{directory}{name}" if not directory or directory.endswith("/") else f"{directory}/{name}"
    )


def _glob_exists(kinds: dict[str, Any], path: str) -> bool:
    """``os.path.lexists`` on a selector path; a trailing ``/`` requires a directory."""
    kind = kinds.get(path.rstrip("/"))
    if kind is None:
        return False
    return bool(kind[0]) if not path or path.endswith("/") else True


def _glob_select(
    parts: list[str], case_sensitive: bool | None, children: dict[str, Any], kinds: dict[str, Any]
) -> list[str]:
    """Every match of ``parts`` below the scanned root, as normalized relative paths.

    A ``..`` after a wildcard is collapsed and its target matched once, so a pattern cannot
    multiply its states per entry; one that climbs above the scanned root matches nothing.
    """
    steps = _glob_compile(parts, case_sensitive)
    pending: list[tuple[int, str, bool]] = []
    seen: set[tuple[int, str, bool]] = set()
    matches: list[str] = []

    def push(index: int, path: str, exists: bool) -> None:
        trimmed = path.rstrip("/")
        as_directory = bool(trimmed) and trimmed != path
        normalized = _glob_normalize(trimmed)
        if normalized is None:
            return
        if as_directory and normalized:
            normalized += "/"
        state = (index, normalized, exists)
        if state not in seen:
            seen.add(state)
            pending.append(state)

    push(0, "", False)
    while pending:
        index, path, exists = pending.pop()
        step = steps[index]
        kind = step[0]
        if kind == "exists":
            if exists or _glob_exists(kinds, path):
                matches.append(path)
        elif kind == "special":
            joined = path + parts[step[1]]
            if index + 1 < len(parts):
                joined += "/"
            push(index + 1, joined, exists)
        elif kind == "literal":
            push(step[2], path + step[1], False)
        elif kind == "wildcard":
            matcher, following = step[1], step[2]
            directory_only = following < len(parts)
            for name, is_dir, _is_file, _is_symlink in children.get(path.rstrip("/"), ()):
                if matcher is not None and not matcher.matches(name):
                    continue
                entry = _glob_join(path, name)
                if not directory_only:
                    matches.append(entry)
                elif is_dir:
                    push(following, entry + "/", True)
        else:
            following = step[1]
            directory_only = following < len(parts)
            push(following, path, exists)
            directories = [path]
            while directories:
                directory = directories.pop()
                for name, is_dir, _is_file, _is_symlink in children.get(directory.rstrip("/"), ()):
                    is_directory = is_dir
                    if not is_directory and directory_only:
                        continue
                    entry = _glob_join(directory, name)
                    if is_directory:
                        if directory_only:
                            push(following, entry + "/", True)
                        else:
                            matches.append(entry)
                        directories.append(entry)
                    else:
                        matches.append(entry)
    return matches


def _glob_paths(
    filesystem: Any,
    base: str,
    pattern: Any,
    *,
    case_sensitive: Any,
    path_type: Any,
    recursive: bool,
) -> Any:
    """``Path.glob``/``Path.rglob``: one scan, then the selector run over that snapshot.

    ``recurse_symlinks`` is accepted and changes nothing: mounts do not model symlinks, so no
    ``**`` has a link to descend into.
    """
    text = _glob_pattern(pattern)
    if recursive and not text.startswith("/"):
        text = f"**/{text}"
    parts = _glob_parts(text)
    sensitive = None if case_sensitive is None else bool(case_sensitive)
    prefix, rest = _glob_prefix(parts, sensitive)
    require_dir = prefix.endswith("/")
    root = _path_join([base, prefix.rstrip("/")]) if prefix.strip("/") else base
    if not rest:
        # An all-literal pattern names one path: it exists, and a trailing `/` wants a directory.
        try:
            found = filesystem.is_dir(root) if require_dir else filesystem.exists(root)
        except OSError:
            return iter(())
        return iter([path_type(root)] if found else [])
    try:
        entries = filesystem.scan(root)
    except OSError:
        # `Path.glob` swallows the scan's `OSError` and answers nothing, as CPython does for an
        # unreadable directory (`docs/limitations/pathlib.md`).
        return iter(())
    children, kinds = _walk_entries(entries)
    relative = _glob_select(rest, sensitive, children, kinds)
    last_part = parts[-1]
    strip = last_part in ("", "**")
    matches = []
    for found in relative:
        if strip and found.endswith("/"):
            found = found[:-1]
        matches.append(path_type(root if not found else _path_join([root, found])))
    return iter(matches)


def _fspath(path: Any) -> Any:
    """``os.fspath``: ``str``, ``bytes`` and the sandbox's own ``pathlib.Path``.

    ``docs/limitations/os.md`` refuses the ``__fspath__`` protocol, so a user class is rejected
    even when it defines that method; only the virtual path type registered below is accepted.
    """
    if isinstance(path, str | bytes):
        return path
    base = globals().get("_PathBase")
    if base is not None and isinstance(path, base | _DirEntry):
        return path.spelling
    raise MontyExit(
        EXCEPTION_CLASSES["TypeError"](
            f"expected str, bytes or os.PathLike object, not {_type_name(path)}"
        )
    )


def _getenv(interp: Any, name: Any, default: Any = None) -> Any:
    """``os.getenv``: the session's environment, with CPython's ``_Environ`` key check."""
    if not isinstance(name, str):
        raise EXCEPTION_CLASSES["TypeError"](f"str expected, not {_type_name(name)}")
    return session_environ(interp).get(name, default)


def session_environ(interp: Any) -> dict[str, str]:
    """The session's curated environment: what ``os.environ`` and ``os.getenv`` read.

    The core installs it on ``interp.environ`` (the ``checkout(os_policy={'environ': ...})`` /
    ``feed_run(environ=...)`` hook); until something does, nothing is visible, which is the
    reference's documented default. Entries that are not ``str`` are ignored, as ``expandvars``
    ignores them.
    """
    environment = getattr(interp, "environ", None)
    if not isinstance(environment, dict):
        return {}
    return {
        key: value
        for key, value in environment.items()
        if isinstance(key, str) and isinstance(value, str)
    }


#: ``os.path`` calls the reference answers through ``os.stat``, the host environment or the mounts.
_POSPATH_HOST_CALLS = (
    "exists",
    "isfile",
    "isdir",
    "islink",
    "lexists",
    "ismount",
    "samefile",
    "samestat",
    "getsize",
    "getmtime",
    "getatime",
    "getctime",
    "realpath",
    "expanduser",
    "expandvars",
    "abspath",
    "relpath",
)

_POSIXPATH_NAMES = [
    "join",
    "split",
    "splitext",
    "splitdrive",
    "basename",
    "dirname",
    "normpath",
    "normcase",
    "commonprefix",
    "commonpath",
    "isabs",
    "sep",
    "pathsep",
    "curdir",
    "pardir",
    "extsep",
    "defpath",
]


def build_posixpath(interp: Any) -> SandboxModule:
    """``os.path``: pure string algebra plus predicates answered from the virtual filesystem."""

    def filesystem() -> Any:
        return vfs.session_fs(interp)

    def exists(path: Any) -> bool:
        return filesystem().exists(path)

    def isfile(path: Any) -> bool:
        return filesystem().is_file(path)

    def isdir(path: Any) -> bool:
        return filesystem().is_dir(path)

    def islink(path: Any) -> bool:
        return filesystem().is_symlink(path)

    def lexists(path: Any) -> bool:
        return filesystem().exists(path)

    def ismount(path: Any) -> bool:
        return filesystem().exists(path)

    def samefile(a: Any, b: Any) -> bool:
        first = filesystem().stat(a)
        second = filesystem().stat(b)
        return first.values() == second.values()

    def samestat(a: Any, b: Any) -> bool:
        return a.st_ino == b.st_ino and a.st_dev == b.st_dev

    def getsize(path: Any) -> int:
        return filesystem().stat(path).st_size

    def getmtime(path: Any) -> float:
        return filesystem().stat(path).st_mtime

    def realpath(path: Any, *, strict: Any = False) -> str:
        filesystem().select(path)
        collapsed = filesystem().normalize(path)
        if strict and not filesystem().exists(collapsed):
            raise MontyExit(
                EXCEPTION_CLASSES["FileNotFoundError"](
                    f"[Errno 2] No such file or directory: {collapsed!r}"
                )
            )
        return collapsed

    def expanduser(path: Any) -> Any:
        # Only $HOME is consulted, through the host; with no environment the path is unchanged.
        return path

    def expandvars(path: Any) -> Any:
        return path

    attrs = expose(interp, posixpath, _POSIXPATH_NAMES)
    attrs.update(
        {
            "exists": fn("exists", exists),
            "isfile": fn("isfile", isfile),
            "isdir": fn("isdir", isdir),
            "islink": fn("islink", islink),
            "lexists": fn("lexists", lexists),
            "ismount": fn("ismount", ismount),
            "samefile": fn("samefile", samefile),
            "samestat": fn("samestat", samestat),
            "getsize": fn("getsize", getsize),
            "getmtime": fn("getmtime", getmtime),
            "getatime": fn("getatime", getmtime),
            "getctime": fn("getctime", getmtime),
            "realpath": fn("realpath", realpath),
            "expanduser": fn("expanduser", expanduser),
            "expandvars": fn("expandvars", expandvars),
            "abspath": fn("abspath", lambda path: filesystem().normalize(path)),
            "relpath": fn("relpath", _relpath(interp)),
            "supports_unicode_filenames": False,
            "altsep": None,
            "devnull": "/dev/null",
            "isjunction": fn("isjunction", lambda path: _fspath_then(interp, path, False)),
            "isdevdrive": fn("isdevdrive", lambda path: _fspath_then(interp, path, False)),
            "splitroot": fn("splitroot", _splitroot(interp)),
        }
    )
    return module("posixpath", attrs)


def _fspath_then(interp: Any, path: Any, answer: Any) -> Any:
    """Validate a path argument with ``os.fspath`` and then answer a Windows-only predicate.

    ``isjunction`` and ``isdevdrive`` are Windows concepts, so the answer is always the constant;
    the argument is still checked, because CPython's shape check runs first.
    """
    del interp
    _fspath(path)
    return answer


def _splitroot(interp: Any) -> Any:
    """``os.path.splitroot``: ``('', root, tail)``, where the root is ``/``, ``//`` or empty."""
    del interp

    def splitroot(path: Any) -> Any:
        text = _fspath(path)
        if not text.startswith("/"):
            return ("", "", text)
        if len(text) > 1 and text[1] == "/" and (len(text) == 2 or text[2] != "/"):
            return ("", "//", text[2:])
        return ("", "/", text[1:])

    return splitroot


def _relpath(interp: Any) -> Any:
    def relpath(path: Any, start: Any = None) -> str:
        origin = start if start is not None else vfs.session_fs(interp).getcwd()
        return posixpath.relpath(path, origin)

    return relpath


def _path_alias(interp: Any) -> SandboxModule:
    """``os.path`` is the same object as ``posixpath``, so both names behave identically."""
    cached = interp._modules.get("posixpath")
    if cached is not None:
        return cached
    built = build_posixpath(interp)
    built.name = "posixpath"
    interp._modules["posixpath"] = built
    return built


# -- pathlib ----------------------------------------------------------------


class _PathBase:
    """``pathlib.Path``: POSIX path algebra over one spelling, plus the virtual filesystem's I/O.

    Construction is pure, so a path can be built with no mount at all; every method that
    reaches the filesystem goes through the session's
    :class:`~sandbox.rt.fs.VirtualFS`, which denies a path no mount covers.
    """

    __slots__ = ("_interp", "spelling")

    def __init__(self, *parts: Any) -> None:
        self.spelling = _path_join(parts)

    # -- spelling
    def __str__(self) -> str:
        return self.spelling

    def __repr__(self) -> str:
        return f"PosixPath({self.spelling!r})"

    def __eq__(self, other: Any) -> Any:
        if isinstance(other, _PathBase):
            return self.spelling == other.spelling
        return NotImplemented

    def __hash__(self) -> int:
        return hash(self.spelling)

    def __truediv__(self, other: Any) -> Any:
        return type(self)(self.spelling, other)

    def __rtruediv__(self, other: Any) -> Any:
        return type(self)(other, self.spelling)

    def __fspath__(self) -> str:
        return self.spelling

    # -- algebra
    @property
    def parts(self) -> tuple[str, ...]:
        pieces = tuple(part for part in self.spelling.split("/") if part not in ("", "."))
        return (("/",) if self.spelling.startswith("/") else ()) + pieces

    @property
    def drive(self) -> str:
        return ""

    @property
    def root(self) -> str:
        return "/" if self.spelling.startswith("/") else ""

    @property
    def anchor(self) -> str:
        return self.root

    @property
    def name(self) -> str:
        if self.spelling in ("", ".", "/"):
            return ""
        return self.spelling.rstrip("/").rpartition("/")[2]

    @property
    def parent(self) -> Any:
        head = self.spelling.rstrip("/").rpartition("/")[0]
        return type(self)(head or ("/" if self.spelling.startswith("/") else "."))

    @property
    def parents(self) -> tuple[Any, ...]:
        chain: list[Any] = []
        current = self.parent
        while current != chain[-1] if chain else True:
            chain.append(current)
            if current.spelling in ("/", "."):
                break
            current = current.parent
        return tuple(chain)

    @property
    def suffix(self) -> str:
        name = self.name
        index = name.rfind(".")
        return "" if index <= 0 or name in (".", "..") else name[index:]

    @property
    def suffixes(self) -> list[str]:
        name = self.name
        if name.startswith("."):
            name = name[1:]
        return [f".{part}" for part in name.split(".")[1:]] if "." in name else []

    @property
    def stem(self) -> str:
        name = self.name
        suffix = self.suffix
        return name[: -len(suffix)] if suffix else name

    def as_posix(self) -> str:
        return self.spelling

    def is_absolute(self) -> bool:
        return self.spelling.startswith("/")

    def is_reserved(self) -> bool:
        return False

    def joinpath(self, *parts: Any) -> Any:
        return type(self)(self.spelling, *parts)

    def with_name(self, name: str) -> Any:
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("with_name() argument must be a string")
            )
        head, _, _tail = self.spelling.rpartition("/")
        return type(self)(head, name)

    def with_suffix(self, suffix: str) -> Any:
        if not isinstance(suffix, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"]("with_suffix() argument must be a string")
            )
        if suffix and not suffix.startswith("."):
            raise MontyExit(EXCEPTION_CLASSES["ValueError"]("Invalid suffix " + repr(suffix)))
        stem = self.stem
        return self.with_name(stem + suffix)

    def with_stem(self, stem: str) -> Any:
        return self.with_name(stem + self.suffix)

    def relative_to(self, *other: Any) -> Any:
        target = _path_join(other)
        mine = self.spelling.rstrip("/")
        target = target.rstrip("/")
        if target in ("", "."):
            return type(self)(mine or ".")
        if mine == target:
            return type(self)(".")
        if mine.startswith(target + "/"):
            return type(self)(mine[len(target) + 1 :])
        raise MontyExit(
            EXCEPTION_CLASSES["ValueError"](
                f"{self.spelling!r} is not in the subpath of {target!r}"
            )
        )

    def is_relative_to(self, *other: Any) -> bool:
        try:
            self.relative_to(*other)
        except MontyExit:
            return False
        return True

    def match(self, pattern: Any, *, case_sensitive: Any = None) -> bool:
        del case_sensitive
        import fnmatch as _fnmatch

        text = str(pattern)
        candidate = self.spelling
        if not text.startswith("/"):
            candidate = self.name if "/" not in text else candidate
        return _fnmatch.fnmatchcase(candidate, text)

    # -- the filesystem
    def _fs(self) -> Any:
        return vfs.session_fs(self._interp)

    def cwd(self) -> Any:
        return type(self)(self._fs().getcwd())

    def exists(self, *, follow_symlinks: Any = True) -> bool:
        del follow_symlinks
        return self._fs().exists(self.spelling)

    def is_file(self) -> bool:
        return self._fs().is_file(self.spelling)

    def is_dir(self) -> bool:
        return self._fs().is_dir(self.spelling)

    def is_symlink(self) -> bool:
        return self._fs().is_symlink(self.spelling)

    def stat(self, *, follow_symlinks: Any = True) -> Any:
        del follow_symlinks
        return _stat_result(self._fs().stat(self.spelling))

    def read_text(self, encoding: Any = None, errors: Any = None, newline: Any = None) -> str:
        del encoding, errors
        return self.open("r", newline=newline).read()

    def read_bytes(self) -> bytes:
        return self._fs().read_bytes(self.spelling)

    def write_text(
        self, data: Any, encoding: Any = None, errors: Any = None, newline: Any = None
    ) -> int:
        del encoding, errors
        if not isinstance(data, str):
            raise EXCEPTION_CLASSES["TypeError"](
                f"data must be str, not {_sandbox_type_name(self._interp, data)}"
            )
        handle = self.open("w", newline=newline)
        written = handle.write(data)
        handle.close()
        return written

    def write_bytes(self, data: Any) -> int:
        if not isinstance(data, bytes | bytearray | memoryview):
            raise EXCEPTION_CLASSES["TypeError"](
                "memoryview: a bytes-like object is required, not "
                f"{_sandbox_type_name(self._interp, data)!r}"
            )
        return self._fs().write_bytes(self.spelling, bytes(data))

    def open(self, mode: Any = "r", *args: Any, **kwargs: Any) -> Any:
        return vfs.open_file(
            self._interp, self.spelling, mode, *args, **kwargs, classes=_STREAM_CLASSES
        )

    def iterdir(self) -> list[Any]:
        return [type(self)(self.spelling, name) for name in self._fs().iterdir(self.spelling)]

    def glob(
        self, pattern: Any, *, case_sensitive: Any = None, recurse_symlinks: Any = False
    ) -> Any:
        return _glob_paths(
            self._fs(),
            self.spelling,
            pattern,
            case_sensitive=case_sensitive,
            path_type=type(self),
            recursive=False,
        )

    def rglob(
        self, pattern: Any, *, case_sensitive: Any = None, recurse_symlinks: Any = False
    ) -> Any:
        return _glob_paths(
            self._fs(),
            self.spelling,
            pattern,
            case_sensitive=case_sensitive,
            path_type=type(self),
            recursive=True,
        )

    def walk(
        self, top_down: Any = True, on_error: Any = None, follow_symlinks: Any = False
    ) -> Any:
        return _start_walk(
            self._interp,
            self._fs(),
            self.spelling,
            topdown=bool(top_down),
            onerror=on_error,
            followlinks=bool(follow_symlinks),
            path_type=type(self),
        )

    def mkdir(self, mode: Any = 0o777, parents: Any = False, exist_ok: Any = False) -> None:
        del mode
        self._fs().mkdir(self.spelling, parents=bool(parents), exist_ok=bool(exist_ok))

    def unlink(self, missing_ok: Any = False) -> None:
        self._fs().unlink(self.spelling, missing_ok=bool(missing_ok))

    def rmdir(self) -> None:
        self._fs().rmdir(self.spelling)

    def rename(self, target: Any) -> Any:
        self._fs().rename(self.spelling, target)
        return type(self)(target)

    def replace(self, target: Any) -> Any:
        self._fs().rename(self.spelling, target)
        return type(self)(target)

    def resolve(self, strict: Any = False) -> Any:
        del strict
        return type(self)(self._fs().normalize(self.spelling))

    def absolute(self) -> Any:
        return type(self)(self._fs().normalize(self.spelling))

    def samefile(self, other: Any) -> bool:
        return self._fs().stat(self.spelling).values() == self._fs().stat(other).values()

    def touch(self, mode: Any = 0o666, exist_ok: Any = True) -> None:
        del mode
        if not exist_ok and self._fs().exists(self.spelling):
            raise MontyExit(
                EXCEPTION_CLASSES["FileExistsError"](
                    f"[Errno 17] File exists: {self._fs().normalize(self.spelling)!r}"
                )
            )
        self._fs().create(self.spelling, truncate=False)


#: CPython's binding errors name the sandbox's class, so they must not read `_PathBase`.
for _path_member, _path_member_value in vars(_PathBase).items():
    if not _path_member.startswith("__") and callable(_path_member_value):
        _path_member_value.__qualname__ = f"Path.{_path_member}"


def _path_join(parts: Any) -> str:
    """CPython's ``Path(*parts)`` spelling: backslashes are separators, ``''`` is ``'.'``."""
    text = ""
    for part in parts:
        piece = str(part.spelling if isinstance(part, _PathBase | _DirEntry) else part).replace(
            "\\", "/"
        )
        if not piece or piece == ".":
            continue
        text = piece if not text or piece.startswith("/") else text.rstrip("/") + "/" + piece
    if not text:
        return "."
    text = (
        "/" + "/".join(piece for piece in text.split("/") if piece)
        if text.startswith("/")
        else text
    )
    return text


def _path_class(interp: Any) -> type:
    """The session's ``Path``: construction is pure, I/O follows the session's mounts."""
    return type("Path", (_PathBase,), {"_interp": interp})


def build_pathlib(interp: Any) -> SandboxModule:
    # Only Path is exported; the pure/windows spellings are not separate names
    # (docs/limitations/pathlib.md), though Path reports itself as PosixPath.
    return module("pathlib", {"Path": klass(interp, "PosixPath", _path_class(interp))})


# -- typing -----------------------------------------------------------------


class _TypingMarker:
    """An inert typing marker: usable as an annotation, never subscriptable."""

    __slots__ = ("_spelling",)

    def __init__(self, spelling: str) -> None:
        self._spelling = spelling

    def __getitem__(self, item: Any) -> Any:
        del item
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"{self._spelling} is not subscriptable"))

    def __repr__(self) -> str:
        return self._spelling


class _TypeVar:
    """``typing.TypeVar``: an inert name, as Monty's typing has no resolution machinery."""

    __slots__ = ("_name",)

    def __init__(self, name: Any, *constraints: Any, **kwargs: Any) -> None:
        del constraints, kwargs
        if not isinstance(name, str):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    f"TypeVar() argument 'name' must be str, not {_type_name(name)}"
                )
            )
        self._name = name

    def __getitem__(self, item: Any) -> Any:
        del item
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"{self!r} is not subscriptable"))

    def __repr__(self) -> str:
        return f"~{self._name}"


class _Alias:
    """A subscripted typing form, printed the way CPython prints it (``typing.List[int]``)."""

    __slots__ = ("_form", "_items")

    def __init__(self, form: _Form, items: tuple[Any, ...]) -> None:
        self._form = form
        self._items = items

    def __getitem__(self, item: Any) -> Any:
        del item
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"{self!r} is not subscriptable"))

    def __eq__(self, other: Any) -> Any:
        if isinstance(other, _Alias):
            return self._form is other._form and self._items == other._items
        return NotImplemented

    def __hash__(self) -> int:
        return hash((self._form._spelling, self._items))

    def __repr__(self) -> str:
        inner = ", ".join(_arg_repr(item) for item in self._items)
        return f"{self._form._spelling}[{inner}]"


class _Form:
    """A generic typing form: subscripting it builds an :class:`_Alias`."""

    __slots__ = ("_spelling",)

    def __init__(self, spelling: str) -> None:
        self._spelling = spelling

    def __getitem__(self, item: Any) -> _Alias:
        items = item if isinstance(item, tuple) else (item,)
        if self._spelling == "typing.Annotated" and len(items) < 2:
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](
                    "Annotated[...] should be used with at least two arguments "
                    "(a type and an annotation)"
                )
            )
        return _Alias(self, items)

    def __repr__(self) -> str:
        return self._spelling


class _Union:
    """``typing.Optional[X]`` / ``typing.Union[X, Y]``, printed as ``X | Y``."""

    __slots__ = ("_members",)

    def __init__(self, members: tuple[Any, ...]) -> None:
        self._members = members

    def __or__(self, other: Any) -> _Union:
        return _Union((*self._members, other))

    def __getitem__(self, item: Any) -> Any:
        del item
        raise MontyExit(EXCEPTION_CLASSES["TypeError"](f"{self!r} is not subscriptable"))

    def __eq__(self, other: Any) -> Any:
        if isinstance(other, _Union):
            return set(self._members) == set(other._members)
        return NotImplemented

    def __hash__(self) -> int:
        return hash(frozenset(self._members))

    def __repr__(self) -> str:
        return " | ".join(
            "None" if member is None else _arg_repr(member) for member in self._members
        )


class _UnionForm:
    """``typing.Union`` / ``typing.Optional``, which build a :class:`_Union`."""

    __slots__ = ("_optional", "_spelling")

    def __init__(self, spelling: str, optional: bool = False) -> None:
        self._spelling = spelling
        self._optional = optional

    def __getitem__(self, item: Any) -> _Union:
        items = item if isinstance(item, tuple) else (item,)
        if self._optional:
            if len(items) != 1:
                raise MontyExit(
                    EXCEPTION_CLASSES["TypeError"](
                        "Optional[...] must have exactly one type argument"
                    )
                )
            return _Union((items[0], None))
        return _Union(items)

    def __repr__(self) -> str:
        return self._spelling


_qualify(_TypingMarker, "typing", "_AnyMeta")
_qualify(_TypeVar, "typing", "TypeVar")
_qualify(_Alias, "typing", "_GenericAlias")
_qualify(_Form, "typing", "_SpecialForm")
_qualify(_Union, "typing", "Union")
_qualify(_UnionForm, "typing", "_SpecialForm")


def _arg_repr(value: Any) -> str:
    """How an alias argument prints: a bare name for types, the form's own repr otherwise."""
    if value is None:
        return "NoneType"
    if isinstance(value, str):
        return repr(value)
    if isinstance(value, _Alias | _Union | _Form | _TypingMarker | _TypeVar):
        return repr(value)
    name = getattr(value, "__name__", None)
    if isinstance(name, str):
        return name
    return repr(value)


def _cast(typ: Any, val: Any) -> Any:
    """``typing.cast``: a no-op at runtime, so the value passes through unchanged."""
    del typ
    return val


def _assert_type(val: Any, typ: Any) -> Any:
    del typ
    return val


def _assert_never(arg: Any) -> Any:
    raise MontyExit(
        EXCEPTION_CLASSES["AssertionError"](f"Expected code to be unreachable, but got: {arg!r}")
    )


def build_typing(interp: Any) -> SandboxModule:
    """``typing``: the forms, aliases, unions and ``get_type_hints`` (``typing.md``).

    The values themselves live in :mod:`sandbox.rt.typing_rt`, because the aliases and unions
    they build are sandbox values the interpreter's own operators and ``isinstance`` reach.
    """
    from sandbox.rt import typing_rt

    attrs = typing_rt.build_typing(interp)
    # The value types are already named for every session (``register_types``), so the module
    # exports those same wrappers: ``type(int | None) is typing.Union``.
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

    # `class__type_introspection.py`: both report the public names, never this file's prefixes.
    _qualify(typing_rt._Format, "annotationlib", "Format")
    _qualify(typing_rt._ForwardRef, "annotationlib", "ForwardRef")
    attrs = typing_rt.build_annotationlib(interp)
    # `typing.ForwardRef is annotationlib.ForwardRef`, so both modules export one wrapper, the
    # one the session already registered from either side.
    for name, cls in (("Format", typing_rt._Format), ("ForwardRef", typing_rt._ForwardRef)):
        wrapper = interp.native_classes.get(cls) or klass(
            interp, name, cls, display=f"annotationlib.{name}"
        )
        # One shared type reports one home, and CPython's is `annotationlib`.
        wrapper.display = f"annotationlib.{name}"
        attrs[name] = wrapper
    attrs["get_annotations"] = fn("get_annotations", typing_rt.get_annotations)
    return module("annotationlib", attrs)


# -- asyncio ----------------------------------------------------------------


def build_asyncio(interp: Any) -> SandboxModule:
    """``asyncio`` lives in ``aio.py`` now that phase P4 gives it a scheduler."""
    from sandbox.rt.stdlib.aio import build_asyncio as build

    return build(interp)


# -- builtins ---------------------------------------------------------------


def build_builtins_module(interp: Any) -> SandboxModule:
    return module("builtins", dict(interp.builtins))
