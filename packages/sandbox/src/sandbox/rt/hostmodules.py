"""Host modules: what ``external_modules`` hands a snippet, and the files behind an unknown import.

``docs/limitations/modules.md`` §Host modules: an import the sandbox cannot answer itself asks the
host for the *top-level* name, and a dotted import reads the remaining components as successive
attributes of the host's module. The host's answer becomes the snippet's module object with these
differences from CPython:

* A dunder attribute, ``m.__name__`` and ``m.__dict__`` included, raises ``AttributeError``.
* Every import requests the module again, so ``import m as a; import m as b`` leaves
  ``a is not b``; a call still runs the host's *current* attribute.
* Assigning an attribute raises, and a host exception raised while resolving the module is the
  import's error.
* A host module is always a package, so a missing submodule — or an attribute that is not a
  module — reads ``No module named 'm.x'``, and ``from m import x`` for a missing name reads
  ``cannot import name 'x' from 'm' (unknown location)``.
* A Python class among the attributes becomes a host function, so ``m.X()`` constructs on the
  host while ``isinstance(v, m.X)`` is a ``TypeError``.

Function attributes reach the snippet as host functions named by their dotted path and cached per
session by that path: that is why ``tools.add_ints is t.add_ints`` holds across two imports that
bound distinct module objects.

When the host has no module of the name, the import runs a file from the working directory instead
(``§Modules from files``): ``<name>/__init__.py``, then ``<name>.py``, executed as a module body
with ``__name__``/``__file__``/``__package__`` (and ``__path__`` for a package) and cached for the
session by dotted name. A body that raises is dropped from the cache, so the next import runs it
again.
"""

from __future__ import annotations

import keyword
import types
import uuid
from collections.abc import Mapping
from typing import Any

from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit
from sandbox.rt.externals import HostFunction, import_result
from sandbox.rt.stdlib._facade import SandboxModule

__all__ = [
    "ExternalModule",
    "FileModule",
    "HostModule",
    "ModuleStore",
    "find_module_file",
    "import_host_module",
    "module_attr",
    "module_label",
    "module_location",
    "module_name_value",
    "module_names",
    "run_module_source",
]

_MODULE_TYPES = (types.ModuleType,)

#: Only the first 32 ``__path__`` entries of a package are searched (``modules.md``).
MAX_PATH_ENTRIES = 32


class ExternalModule:
    """One ``external_modules`` entry: the attributes a host module hands over.

    The module is frozen once made, as the reference's is: ``attrs`` is a dict copied at
    construction and copied again when read, every key must be an identifier that is not a
    keyword, a value that is itself an :class:`ExternalModule` (or a module object) is a submodule
    imported by its key, and a submodule may not be named after a module the sandbox already
    provides. ``stubs`` is the ``.pyi`` source a type-checking session checks against, and ``id``
    is the module's identity, which is what a module crossing back to the host carries.
    """

    __slots__ = ("_attrs", "_stubs", "id")

    def __init__(self, attrs: Any = None, *, stubs: Any = None, id: Any = None) -> None:
        if attrs is None:
            attrs = {}
        if not isinstance(attrs, dict):
            raise TypeError(f"ExternalModule attrs must be a dict, not {type(attrs).__name__}")
        if stubs is not None and not isinstance(stubs, str):
            raise TypeError(f"{type(stubs).__name__!r} object is not an instance of 'str'")
        if id is not None and not isinstance(id, uuid.UUID):
            raise TypeError("ExternalModule id must be a uuid.UUID")
        self._attrs: dict[str, Any] = {}
        for key, value in attrs.items():
            if not isinstance(key, str):
                raise TypeError(
                    f"ExternalModule attrs must have str keys, not {type(key).__name__}"
                )
            if not key.isidentifier() or keyword.iskeyword(key):
                raise ValueError(f"ExternalModule attrs must have identifier keys, not {key!r}")
            if key in self._attrs:
                raise ValueError(f"ExternalModule attrs has the key {key!r} twice")
            if _is_module_value(value):
                _check_submodule_name(key)
            self._attrs[key] = value
        self._stubs = stubs
        self.id = uuid.uuid4() if id is None else id

    @property
    def attrs(self) -> dict[str, Any]:
        """A copy of the attributes: editing it does not reach the sandbox."""
        return dict(self._attrs)

    @property
    def stubs(self) -> Any:
        """The ``.pyi`` source a type-checking session checks this module against."""
        return self._stubs

    def public(self) -> list[tuple[str, Any]]:
        """The attributes an import binds, in the order the host declared them."""
        return [(name, value) for name, value in self._attrs.items() if not name.startswith("_")]

    def attr(self, name: str) -> Any:
        """One public attribute; ``KeyError`` when the host has no such name."""
        if name.startswith("_"):
            raise KeyError(name)
        return self._attrs[name]

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, ExternalModule):
            return NotImplemented
        return (self._attrs, self._stubs, self.id) == (other._attrs, other._stubs, other.id)

    def __hash__(self) -> int:
        return hash(self.id)

    def __repr__(self) -> str:
        extra = "" if self._stubs is None else f", stubs={self._stubs!r}"
        return f"ExternalModule({self._attrs!r}{extra}, id={self.id!r})"


class HostModule(SandboxModule):
    """A snippet's module object: the name it was imported by and the attributes it exports."""

    __slots__ = ()


class FileModule(SandboxModule):
    """A module a snippet's own file built: its namespace is writable and its file is known.

    The reference treats such a module as CPython does: ``m.x = 1`` rebinds the module's globals,
    ``m.__name__``/``m.__file__``/``m.__package__`` read the namespace (a body that rebinds
    ``__name__`` renames the module), a package carries ``__path__``, and ``repr`` names the file.
    """

    __slots__ = ("origin", "partial")

    def __init__(self, name: str, attrs: dict[str, Any], origin: str) -> None:
        super().__init__(name, attrs)
        self.origin = origin
        #: A module whose body is still running: ``from`` it says so instead of failing plainly.
        self.partial = True

    @property
    def display_name(self) -> str:
        """The name the attribute errors spell, which a body may rebind."""
        name = self.attrs.get("__name__", self.name)
        return name if isinstance(name, str) else ""

    @property
    def search(self) -> list[str] | None:
        """``__path__`` as the sandbox holds it, or ``None`` for a module that is not a package.

        A body may assign ``__path__`` itself, and the reference reads a list, a tuple or a named
        tuple alike.
        """
        path = self.attrs.get("__path__")
        if isinstance(path, list | tuple):
            return list(path)
        return None

    def get_attribute(self, interp: Any, name: str) -> Any:
        if name in self.attrs:
            return self.attrs[name]
        label = self.display_name
        raise MontyExit(
            EXCEPTION_CLASSES["AttributeError"](
                f"module {label!r} has no attribute {name!r}"
                if label
                else f"module has no attribute {name!r}"
            )
        )

    def set_attribute(self, name: str, value: Any) -> None:
        self.attrs[name] = value

    def __repr__(self) -> str:
        return f"<module {self.name!r} from {self.origin!r}>"


class ModuleFunction(HostFunction):
    """A host module's callable as the snippet sees it: a function named by its dotted path."""

    __slots__ = ()

    def display_repr(self) -> str:
        return f"<function {self.name} at {hex(id(self))}>"


class ModuleAttribute:
    """The body of a :class:`ModuleFunction`: it resolves the attribute again on every call.

    Resolving at call time is what makes a retained function value run the host's current
    attribute after the host rebinds it, as the reference documents.
    """

    __slots__ = ("name", "path", "store")

    def __init__(self, store: ModuleStore, path: str, name: str) -> None:
        self.store = store
        self.path = path
        self.name = name

    def __call__(self, *args: Any, **kwargs: Any) -> Any:
        from sandbox.rt.suspension import external_result

        try:
            value = self.store.attribute(self.path, self.name)
        except KeyError:
            raise MontyExit(
                EXCEPTION_CLASSES["AttributeError"](
                    f"module '{self.path}' has no attribute '{self.name}'"
                )
            ) from None
        if not callable(value):
            raise MontyExit(
                EXCEPTION_CLASSES["TypeError"](f"{type(value).__name__!r} object is not callable")
            )
        dotted = f"{self.path}.{self.name}"
        # A parked call is answered from the feed's own lookup by its dotted name, which no
        # identifier can collide with, so the module's attribute is published there first.
        lookup = getattr(self.store.interp, "external_lookup", None)
        if lookup is not None:
            lookup[dotted] = value
        return external_result(self.store.interp, dotted, value, args, kwargs)

    def __repr__(self) -> str:
        return f"{self.path}.{self.name}"


class ModuleStore:
    """A session's ``external_modules`` plus the caches an import builds on them.

    ``entries`` maps a module name to an :class:`ExternalModule` or to a factory that returns one;
    a factory runs at the first import of its name and its result is cached for the session. The
    two caches below outlive a feed, as the reference's session-scoped ones do: ``functions`` by
    dotted path (so a function value survives a re-import) and ``file_modules`` by dotted name (so
    a module file edited after its first import is not read again).
    """

    __slots__ = ("entries", "file_modules", "file_packages", "functions", "interp", "resolved")

    def __init__(self, entries: Any = None, *, interp: Any = None) -> None:
        self.interp = interp
        self.entries = _check_entries(entries)
        self.resolved: dict[str, ExternalModule] = {}
        self.functions: dict[str, ModuleFunction] = {}
        self.file_modules: dict[str, FileModule] = {}
        #: Whether the file module of a top-level name is a package (``__init__.py``) or a module.
        self.file_packages: dict[str, bool] = {}

    # -- the import gate ---------------------------------------------------------------
    def lookup(self, dotted: str) -> tuple[SandboxModule | None, str | None]:
        """The module an import of ``dotted`` binds, or the ``ModuleNotFoundError`` message.

        A ``None`` message means this session has no opinion — nothing here knows the name — so the
        import gate reports it as a bundled module would be. Otherwise the message is the
        reference's, which names the first component the walk could not follow.
        """
        parts = dotted.split(".")
        entry, missing = self._walk(parts)
        if missing is not None:
            return (None, f"No module named '{missing}'")
        if entry is None:
            module = self.file_module(dotted)
            if module is not None:
                return (module, None)
            return (None, self._file_missing(dotted, parts))
        return (self.module_value(dotted, entry), None)

    def _file_missing(self, dotted: str, parts: list[str]) -> str | None:
        """The message for a name no file answers, or ``None`` when no file prefix is known.

        The longest known prefix settles it: under a package the missing child names itself, and
        under a plain module the message says that module is not a package.
        """
        for index in range(len(parts) - 1, 0, -1):
            prefix = ".".join(parts[:index])
            known = self.file_packages.get(prefix)
            if known is None:
                continue
            child = ".".join(parts[: index + 1])
            if known:
                return f"No module named '{child}'"
            return f"No module named '{child}'; '{prefix}' is not a package"
        return None

    def module(self, dotted: str) -> SandboxModule | None:
        """The module object for a fresh import of ``dotted``, or ``None`` when nothing has it."""
        return self.lookup(dotted)[0]

    def attribute(self, path: str, name: str) -> Any:
        """A public attribute of the host module at ``path``, or ``KeyError``."""
        entry, _missing = self._walk(path.split("."))
        if entry is None:
            raise KeyError(name)
        return entry.attr(name)

    def entry(self, name: str) -> ExternalModule | None:
        """The host module the top-level ``name`` names, running its factory at most once.

        Only a factory's result is cached: `external_modules` is read live, so a host may discover
        a module mid-session and may replace one, and the next import sees the change.
        """
        if name not in self.entries:
            return None
        raw = self.entries[name]
        if isinstance(raw, ExternalModule):
            return raw
        # A class constructs instances rather than returning a module, so it is refused by shape
        # before it is called.
        if not callable(raw) or isinstance(raw, type):
            raise TypeError(
                f"external_modules[{name!r}] must be an ExternalModule or a callable "
                f"returning one, not {_entry_shape(raw)}"
            )
        found = self.resolved.get(name)
        if found is not None:
            return found
        result = raw()
        if not isinstance(result, ExternalModule):
            raise TypeError(
                f"external_modules[{name!r}]() returned {type(result).__name__}, "
                "not an ExternalModule"
            )
        self.resolved[name] = result
        return result

    # -- module values -----------------------------------------------------------------
    def module_value(self, path: str, entry: ExternalModule) -> HostModule:
        """The snippet's module object for one import: its attributes at this moment."""
        attrs: dict[str, Any] = {}
        for name, value in entry.public():
            attrs[name] = self._convert(f"{path}.{name}", value)
        return HostModule(path, attrs)

    def _convert(self, dotted: str, value: Any) -> Any:
        from sandbox.errors import MontyConversionError
        from sandbox.rt.hostobjects import store_for

        if _is_module_value(value):
            return self.module_value(dotted, _as_external(value))
        if callable(value):
            return self._function(dotted)
        store = None if self.interp is None else store_for(self.interp)
        try:
            return import_result(value, store)
        except (TypeError, ValueError) as exc:
            raise MontyConversionError(str(exc)) from None

    def _function(self, dotted: str) -> ModuleFunction:
        found = self.functions.get(dotted)
        if found is not None:
            return found
        path, _, name = dotted.rpartition(".")
        function = ModuleFunction(dotted, ModuleAttribute(self, path, name))
        self.functions[dotted] = function
        return function

    def _walk(self, parts: list[str]) -> tuple[ExternalModule | None, str | None]:
        """The host module the dotted parts name, or the first prefix that answered nothing.

        ``(None, None)`` means the host has nothing for the top-level name, which is what sends
        the import on to the working directory's files.
        """
        entry = self.entry(parts[0])
        if entry is None:
            return (None, None)
        path = parts[0]
        for part in parts[1:]:
            try:
                value = entry.attr(part)
            except KeyError:
                return (None, f"{path}.{part}")
            if not _is_module_value(value):
                return (None, f"{path}.{part}")
            entry = _as_external(value)
            path = f"{path}.{part}"
        return (entry, None)

    # -- modules from files ------------------------------------------------------------
    def file_module(self, dotted: str) -> FileModule | None:
        """The module file ``dotted`` names, run once per session and cached by its dotted name.

        A dotted name searches the parent package's ``__path__`` (the working directory for a
        top-level name), ``<name>/__init__.py`` before ``<name>.py``. The module is cached before
        its body runs, so a circular import sees the partly initialised module; a body that raises
        takes it back out of the cache, so the next import runs it again.
        """
        found = self.file_modules.get(dotted)
        if found is not None:
            return found
        parent, _, last = dotted.rpartition(".")
        package: FileModule | None = None
        dirs = [self._working_directory()]
        if parent:
            package = self.file_module(parent)
            if package is None or package.search is None:
                return None
            dirs = package.search
        candidate = _find_source(self.interp, dirs, last)
        if candidate is None:
            return None
        path, source = candidate
        module = FileModule(dotted, {}, path)
        self.file_modules[dotted] = module
        self.file_packages[dotted] = path.endswith("__init__.py")
        try:
            _run_body(self.interp, module, source)
        except BaseException:
            self.file_modules.pop(dotted, None)
            raise
        module.partial = False
        if package is not None:
            package.attrs[last] = module
        return module

    def _working_directory(self) -> str:
        filesystem = getattr(self.interp, "fs", None)
        cwd = None if filesystem is None else filesystem.getcwd()
        return cwd or "/"


def import_host_module(interp: Any, dotted: str) -> HostModule | None:
    """The host's answer to ``import dotted``, or ``None`` when the session has no host modules.

    A name neither the host nor the working directory answers raises ``ModuleNotFoundError``
    naming the first prefix that answered nothing, which is the message the reference gives.
    """
    store = getattr(interp, "host_modules", None)
    if store is None:
        return None
    store.interp = interp
    module, message = store.lookup(dotted)
    if module is not None:
        return module
    if message is None:
        return None
    raise MontyExit(EXCEPTION_CLASSES["ModuleNotFoundError"](message))


def find_module_file(interp: Any, dotted: str) -> tuple[str, str] | None:
    """The first readable ``<name>/__init__.py`` or ``<name>.py`` for a top-level ``dotted``."""
    name = dotted.rpartition(".")[2]
    return _find_source(interp, [directory_of(interp)], name)


def directory_of(interp: Any) -> str:
    filesystem = getattr(interp, "fs", None)
    cwd = None if filesystem is None else filesystem.getcwd()
    return cwd or "/"


def _find_source(interp: Any, dirs: Any, name: str) -> tuple[str, str] | None:
    """``(<path>, source)`` for the first candidate under ``dirs``, or ``None``.

    A file that cannot be read is skipped rather than raising, so the import goes on to report the
    module as missing.
    """
    filesystem = getattr(interp, "fs", None)
    if filesystem is None:
        return None
    for directory in list(dirs)[:MAX_PATH_ENTRIES]:
        for relative in (f"{name}/__init__.py", f"{name}.py"):
            path = _join(str(directory), relative)
            try:
                if not filesystem.is_file(path):
                    continue
                source = filesystem.read_bytes(path).decode("utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            return (path, source)
    return None


def _join(directory: str, relative: str) -> str:
    return f"/{relative}" if directory == "/" else f"{directory.rstrip('/')}/{relative}"


def _run_body(interp: Any, module: FileModule, source: str) -> None:
    """Execute one module file's source into the module's own namespace."""
    from sandbox.parser import parse
    from sandbox.rt.frame import Frame

    dotted = module.name
    is_package = module.origin.endswith("__init__.py")
    # A package's own initialiser runs with the package as its `__package__`; a module file's is
    # its parent package, which is empty for a top-level module.
    package = dotted if is_package else dotted.rpartition(".")[0]
    attrs = module.attrs
    attrs["__name__"] = dotted
    attrs["__file__"] = module.origin
    attrs["__package__"] = package
    if is_package:
        attrs["__path__"] = [module.origin[: -len("__init__.py")].rstrip("/") or "/"]
    program = parse(source, module.origin)
    frame = Frame("<module>", program.scope, attrs, attrs, None, interp)
    frame.module_package = package
    saved_program = interp.program
    saved_frame = getattr(interp._local, "frame", None)
    interp.program = program
    try:
        interp.run_module(frame)
    finally:
        interp.program = saved_program
        interp._local.frame = saved_frame


def run_module_source(interp: Any, dotted: str, path: str, source: str) -> FileModule:
    """Execute one module file's source and return the module object it built."""
    module = FileModule(dotted, {}, path)
    _run_body(interp, module, source)
    module.partial = False
    return module


def module_attr(interp: Any, module: Any, name: str) -> Any:
    """One attribute of a module object, through whichever kind it is."""
    if isinstance(module, FileModule):
        return module.get_attribute(interp, name)
    return interp.getattr(module, name)


def module_names(interp: Any, module: Any) -> list[str]:
    """Every name a module's namespace holds, in the order the reference reads them."""
    del interp
    return list(getattr(module, "attrs", {}))


def module_name_value(module: Any) -> Any:
    """The ``__name__`` a module's namespace holds, whatever type a body made it."""
    if isinstance(module, FileModule):
        return module.attrs.get("__name__")
    return module.name


def module_label(module: Any) -> str:
    """The name a star import's errors spell: a module body may rebind ``__name__``."""
    if isinstance(module, FileModule):
        return module.display_name
    return module.name


def module_location(module: Any) -> str:
    """The ``from <here>`` half of ``cannot import name``.

    A module with a file names it, a partly initialised one says so, and everything else is an
    "unknown location", which is what CPython says of a builtin module.
    """
    if isinstance(module, FileModule):
        if module.partial:
            return (
                f"partially initialized module {module.display_name!r} "
                f"(most likely due to a circular import) ({module.origin})"
            )
        return f"{module.display_name!r} ({module.origin})"
    return f"{module.name!r} (unknown location)"


def _check_entries(entries: Any) -> Mapping[str, Any]:
    """The host's own mapping, read live so a module discovered mid-session is importable."""
    if entries is None:
        return {}
    if not isinstance(entries, Mapping):
        raise TypeError(
            f"external_modules must be a mapping of module name to ExternalModule, "
            f"not {type(entries).__name__}"
        )
    return entries


def _entry_shape(value: Any) -> str:
    """How the reference names an entry that is neither a module nor a factory."""
    if isinstance(value, type):
        return f"the class {value.__name__}"
    return type(value).__name__


def _check_submodule_name(name: str) -> None:
    """A submodule is imported by its key, so the key may not shadow a module of the sandbox."""
    from sandbox.rt.modules import available

    if name in available():
        raise ValueError(
            f'ExternalModule attrs[{name!r}]: module "{name}" is provided by the sandbox or '
            "its type checker and cannot be replaced"
        )


def _is_module_value(value: Any) -> bool:
    """Whether a host value is a submodule: an :class:`ExternalModule` or a real module object.

    A plain mapping is an *entry* (``external_modules = {"tools": {...}}`` reads well), never a
    submodule: an attribute that is a mapping is a dictionary the module exports.
    """
    return isinstance(value, (ExternalModule, *_MODULE_TYPES))


def _as_external(value: Any) -> ExternalModule:
    return value if isinstance(value, ExternalModule) else ExternalModule(value)


def _module_name_ok(name: str) -> bool:
    return bool(name) and all(part.isidentifier() for part in name.split("."))
