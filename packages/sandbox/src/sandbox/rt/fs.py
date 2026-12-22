"""The sandbox's virtual filesystem and mount table (phase P3 mounts).

Nothing here touches the host disk. A :class:`Mount` maps a virtual path prefix onto one in-memory
tree, and :class:`VirtualFS` is the table of those mounts plus the session's virtual working
directory: it answers every filesystem call the sandbox can make, or refuses it. With no mount
configured the table is empty and every path is denied with the reference's error
(``[Errno 13] Permission denied: '<path>'``), which is what ``docs/filesystem.md`` specifies as the
default.

The contract is ``reff/crates/monty-fs`` with ``reff/docs/filesystem.md``: POSIX virtual paths,
``.``/``..`` collapsed lexically (so they can never escape), the 4096-byte and 64-component limits,
write policy per mount, and CPython's ``[Errno N]`` wording for every failure it shares with it.
"""

from __future__ import annotations

from typing import Any, NoReturn

#: Linux's ``PATH_MAX``, applied on every host (``docs/limitations/filesystem.md``).
MAX_PATH_BYTES = 4096

#: Linux's per-component name limit, applied on every host.
MAX_NAME_BYTES = 255

#: Monty's own depth cap, applied on every host.
MAX_COMPONENTS = 64

#: One directory write charges this much against a mount's ``write_bytes_limit``.
DIRECTORY_WRITE_BYTES = 4096

#: Default byte budget for one mount, shared by retained data and call results.
DEFAULT_MEMORY_USAGE_LIMIT = 50_000_000

#: Default cap on all file content, matching ``OSAccess``'s ``max_total_file_bytes``.
DEFAULT_MAX_TOTAL_FILE_BYTES = 50_000_000

#: A scan examines at most this many entries before refusing.
MAX_SCAN_VISITS = 10_000_000

READ_ONLY = "read-only"
READ_WRITE = "read-write"
OVERLAY = "overlay"
MOUNT_MODES = frozenset({READ_ONLY, READ_WRITE, OVERLAY})

#: Segment shapes a host parser on any OS would read as absolute, so every mount refuses them.
_FORBIDDEN_PREFIX = ":"


# -- errors -----------------------------------------------------------------


def _raise(kind: str, path: str) -> NoReturn:
    number, cls, message = {
        "not_found": (2, FileNotFoundError, "No such file or directory"),
        "permission": (13, PermissionError, "Permission denied"),
        "read_only": (30, PermissionError, "Read-only file system"),
        "exists": (17, FileExistsError, "File exists"),
        "not_dir": (20, NotADirectoryError, "Not a directory"),
        "is_dir": (21, IsADirectoryError, "Is a directory"),
        "no_space": (28, OSError, "No space left on device"),
        "inval": (22, OSError, "Invalid argument"),
    }[kind]
    raise cls(number, f"{message}: {path!r}")


def _too_long(path: str) -> OSError:
    """``ENAMETOOLONG``, quoting the path with its middle elided as the reference does."""
    shown = path if len(path) <= 40 else f"{path[:20]}…{path[-20:]}"
    return OSError(36, f"File name too long: {shown!r}")


# -- the tree ---------------------------------------------------------------


class _Node:
    """One entry: a directory holds ``children``, a file holds ``content``."""

    __slots__ = ("children", "content", "is_dir", "mode", "mtime")

    def __init__(
        self, *, directory: bool, content: bytes = b"", mode: int = 0o644, mtime: float = 0.0
    ) -> None:
        self.is_dir = directory
        self.children: dict[str, _Node] = {}
        self.content = b"" if directory else content
        self.mode = 0o755 if directory else mode
        self.mtime = mtime


#: What ``stat()`` reports, before ``hostmods`` wraps it in the sandbox's ``StatResult``.
STAT_FIELDS = (
    "st_mode",
    "st_ino",
    "st_dev",
    "st_nlink",
    "st_uid",
    "st_gid",
    "st_size",
    "st_atime",
    "st_mtime",
    "st_ctime",
)


class Stat:
    """The ten ``os.stat_result`` fields the reference reports, and nothing else."""

    __slots__ = STAT_FIELDS

    def __init__(self, mode: int, size: int, mtime: float) -> None:
        self.st_mode = mode
        self.st_ino = 0
        self.st_dev = 0
        self.st_nlink = 1
        self.st_uid = 0
        self.st_gid = 0
        self.st_size = size
        self.st_atime = mtime
        self.st_mtime = mtime
        self.st_ctime = mtime

    def values(self) -> tuple[Any, ...]:
        return tuple(getattr(self, field) for field in STAT_FIELDS)


class Mount:
    """One mount: a virtual path prefix, a write policy, and the in-memory tree behind it."""

    __slots__ = (
        "backing",
        "max_total_file_bytes",
        "memory_usage_limit",
        "memory_used",
        "mode",
        "root",
        "virtual_path",
        "write_bytes_limit",
        "written",
    )

    def __init__(
        self,
        virtual_path: str,
        mode: str = OVERLAY,
        *,
        tree: _Node | None = None,
        write_bytes_limit: int | None = None,
        memory_usage_limit: int | None = DEFAULT_MEMORY_USAGE_LIMIT,
        max_total_file_bytes: int | None = DEFAULT_MAX_TOTAL_FILE_BYTES,
    ) -> None:
        if mode not in MOUNT_MODES:
            raise ValueError(
                f"invalid mount mode {mode!r}: expected one of {', '.join(sorted(MOUNT_MODES))}"
            )
        if not isinstance(virtual_path, str) or not virtual_path.startswith("/"):
            raise TypeError(f"virtual_path must be an absolute POSIX path, not {virtual_path!r}")
        self.virtual_path = "/" + "/".join(part for part in virtual_path.split("/") if part)
        self.mode = mode
        self.root = tree if tree is not None else _Node(directory=True)
        # An overlay discards its writes when the feed ends, so it keeps the tree it started
        # from and every feed copies that again (``VirtualFS.begin_feed``).
        self.backing = _copy_tree(self.root) if mode == OVERLAY else None
        self.write_bytes_limit = write_bytes_limit
        self.memory_usage_limit = memory_usage_limit
        self.max_total_file_bytes = max_total_file_bytes
        self.written = 0
        self.memory_used = 0

    @property
    def writable(self) -> bool:
        return self.mode != READ_ONLY

    def charge_write(self, path: str, size: int) -> None:
        """Reserve ``size`` bytes against the mount's write budget before it is written."""
        if self.write_bytes_limit is not None and self.written + size > self.write_bytes_limit:
            raise OSError(28, f"No space left on device: {path!r}")
        self.written += size

    def charge_memory(self, size: int) -> None:
        if (
            self.memory_usage_limit is not None
            and self.memory_used + size > self.memory_usage_limit
        ):
            raise MemoryError(f"mount memory usage limit of {self.memory_usage_limit} exceeded")
        self.memory_used += size

    def check_total_bytes(self, path: str, total: int) -> None:
        if self.max_total_file_bytes is not None and total > self.max_total_file_bytes:
            raise OSError(28, f"No space left on device: {path!r}")

    def __repr__(self) -> str:
        return f"<Mount {self.virtual_path!r} ({self.mode})>"


# -- the mount table --------------------------------------------------------


class VirtualFS:
    """The session's mounts, working directory and every filesystem call the sandbox can make."""

    def __init__(self, mounts: Any = None, cwd: str | None = None, mtime: float = 0.0) -> None:
        self.mounts: list[Mount] = []
        self.mtime = mtime
        for mount in _as_mounts(mounts):
            self.add_mount(mount)
        if cwd is not None:
            # Session setup, not `os.chdir`: the host may start anywhere, including "/".
            self.cwd = _collapse(cwd)
        elif self.mounts:
            self.cwd = self.mounts[0].virtual_path
        else:
            self.cwd = "/"

    # -- configuration
    def begin_feed(self) -> None:
        """Give every overlay mount a fresh overlay: writes from earlier feeds are discarded."""
        for mount in self.mounts:
            if mount.backing is not None:
                mount.root = _copy_tree(mount.backing)
                mount.written = 0
                mount.memory_used = 0

    def add_mount(self, mount: Mount) -> None:
        for existing in self.mounts:
            if existing.virtual_path == mount.virtual_path:
                raise ValueError(
                    f"cannot mount at '{mount.virtual_path}': a mount is already registered "
                    "there; mounts must have distinct virtual paths"
                )
        self.mounts.append(mount)
        self.mounts.sort(key=lambda item: len(item.virtual_path), reverse=True)

    # -- paths
    def absolute(self, path: Any) -> str:
        """Join a relative path onto the working directory, leaving ``.``/``..`` for ``select``."""
        text = _path_text(path)
        if not text:
            _raise("not_found", "")
        if not text.startswith("/"):
            text = f"{self.cwd.rstrip('/')}/{text}"
        _check_limits(text)
        return text

    def normalize(self, path: Any) -> str:
        """The absolute, lexically collapsed form: what error messages and ``resolve`` report."""
        return _collapse(self.absolute(path))

    def select(self, path: Any) -> tuple[Mount, str]:
        """The mount covering ``path`` and the components below it, refusing uncovered paths."""
        return self._select_collapsed(self.normalize(path))

    def _select_collapsed(self, collapsed: str) -> tuple[Mount, str]:
        for mount in self.mounts:
            prefix = mount.virtual_path
            if collapsed == prefix:
                return mount, ""
            if prefix == "/" or collapsed.startswith(prefix + "/"):
                return mount, collapsed[len(prefix) :].lstrip("/")
        _raise("permission", collapsed)

    def _mount_for(self, path: Any) -> tuple[Mount, str, str]:
        collapsed = self.normalize(path)
        mount, relative = self._select_collapsed(collapsed)
        for part in relative.split("/"):
            if not part:
                continue
            if "\\" in part or part.startswith(_FORBIDDEN_PREFIX):
                _raise("permission", collapsed)
        return mount, relative, collapsed

    # -- the working directory
    def getcwd(self) -> str:
        return self.cwd

    def chdir(self, path: Any) -> None:
        collapsed = self.normalize(path)
        mount, _relative = self._select_collapsed(collapsed)
        if not _walk_required(mount, collapsed).is_dir:
            _raise("not_dir", collapsed)
        self.cwd = collapsed or "/"

    # -- lookups
    def find(self, path: Any) -> tuple[Mount, str, str, _Node] | None:
        """The entry ``path`` names, or ``None`` when it is missing (a predicate, not a call)."""
        collapsed = self.normalize(path)
        try:
            mount, relative = self._select_collapsed(collapsed)
        except PermissionError:
            if self.mounts:
                return None
            _raise("permission", collapsed)
        node = _walk(mount, relative, collapsed, quiet=True)
        return None if node is None else (mount, relative, collapsed, node)

    def exists(self, path: Any) -> bool:
        return self.find(path) is not None

    def is_file(self, path: Any) -> bool:
        found = self.find(path)
        return found is not None and not found[3].is_dir

    def is_dir(self, path: Any) -> bool:
        found = self.find(path)
        return found is not None and found[3].is_dir

    def is_symlink(self, path: Any) -> bool:
        """In-memory trees hold no links, so this is always ``False``."""
        return self.find(path) is not None and False

    def stat(self, path: Any, *, follow_symlinks: bool = True) -> Stat:
        del follow_symlinks
        mount, _relative, collapsed = self._mount_for(path)
        node = _walk_required(mount, collapsed)
        size = len(node.content) if not node.is_dir else 0
        kind = 0o040000 if node.is_dir else 0o100000
        return Stat(kind | node.mode, size, node.mtime)

    # -- reading and writing
    def read_bytes(self, path: Any) -> bytes:
        mount, _relative, collapsed = self._mount_for(path)
        node = _walk_required(mount, collapsed)
        if node.is_dir:
            _raise("is_dir", collapsed)
        mount.charge_memory(len(node.content))
        return node.content

    def write_bytes(self, path: Any, data: bytes) -> int:
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        parent, name = _split(collapsed)
        if not name:
            _raise("is_dir", collapsed)
        _check_name(name, collapsed)
        holder = (
            _walk(mount, parent[len(mount.virtual_path) :].lstrip("/"), collapsed, quiet=True)
            if parent
            else mount.root
        )
        if holder is None:
            _raise("not_found", collapsed)
        if not holder.is_dir:
            _raise("not_dir", collapsed)
        existing = holder.children.get(name)
        if existing is not None and existing.is_dir:
            _raise("is_dir", collapsed)
        mount.charge_write(collapsed, len(data))
        mount.check_total_bytes(collapsed, self._total_bytes(mount) + len(data))
        holder.children[name] = _Node(
            directory=False,
            content=bytes(data),
            mode=existing.mode if existing else 0o644,
            mtime=self.mtime,
        )
        return len(data)

    def append_bytes(self, path: Any, data: bytes) -> int:
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        node = _walk_required(mount, collapsed)
        if node.is_dir:
            _raise("is_dir", collapsed)
        mount.charge_write(collapsed, len(data))
        mount.check_total_bytes(collapsed, self._total_bytes(mount) + len(data))
        node.content += bytes(data)
        node.mtime = self.mtime
        return len(data)

    def write_at(self, path: Any, offset: int, data: bytes) -> int:
        """A positional write: ``open()``'s buffered writer, one call at a time."""
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        node = _walk_required(mount, collapsed)
        if node.is_dir:
            _raise("is_dir", collapsed)
        if offset > len(node.content):
            raise ValueError("writing past the end of a file is not supported")
        mount.charge_write(collapsed, len(data))
        mount.check_total_bytes(collapsed, self._total_bytes(mount) + len(data))
        content = node.content
        node.content = content[:offset] + bytes(data) + content[offset + len(data) :]
        node.mtime = self.mtime
        return len(data)

    def truncate(self, path: Any, size: int = 0) -> int:
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        node = _walk_required(mount, collapsed)
        if node.is_dir:
            _raise("is_dir", collapsed)
        if size < 0:
            raise ValueError(f"negative size value {size}")
        mount.charge_write(collapsed, max(0, size - len(node.content)))
        node.content = node.content[:size].ljust(size, b"\0")
        node.mtime = self.mtime
        return size

    def create(self, path: Any, *, exclusive: bool = False, truncate: bool = True) -> None:
        """``open()``'s creation step: make the parent exist check, the file, and its mode."""
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        parent, name = _split(collapsed)
        if not name:
            _raise("is_dir", collapsed)
        _check_name(name, collapsed)
        holder = (
            _walk(mount, parent[len(mount.virtual_path) :].lstrip("/"), collapsed, quiet=True)
            if parent
            else mount.root
        )
        if holder is None:
            _raise("not_found", collapsed)
        if not holder.is_dir:
            _raise("not_dir", collapsed)
        existing = holder.children.get(name)
        if existing is not None and existing.is_dir:
            _raise("is_dir", collapsed)
        if exclusive and existing is not None:
            _raise("exists", collapsed)
        if existing is None:
            holder.children[name] = _Node(directory=False, mtime=self.mtime)
        elif truncate:
            mount.charge_write(collapsed, 0)
            existing.content = b""
            existing.mtime = self.mtime

    # -- directories
    def mkdir(self, path: Any, *, parents: bool = False, exist_ok: bool = False) -> None:
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        if collapsed == mount.virtual_path:
            _raise("permission", collapsed)
        if parents:
            self._mkdir_parents(mount, collapsed, exist_ok)
            return
        parent, name = _split(collapsed)
        if not name:
            _raise("exists", collapsed)
        _check_name(name, collapsed)
        holder = (
            _walk(mount, parent[len(mount.virtual_path) :].lstrip("/"), collapsed, quiet=True)
            if parent
            else mount.root
        )
        if holder is None:
            _raise("not_found", collapsed)
        if not holder.is_dir:
            _raise("not_dir", collapsed)
        existing = holder.children.get(name)
        if existing is not None:
            if existing.is_dir and exist_ok:
                return
            _raise("exists", collapsed)
        mount.charge_write(collapsed, DIRECTORY_WRITE_BYTES)
        holder.children[name] = _Node(directory=True, mtime=self.mtime)

    def _mkdir_parents(self, mount: Mount, collapsed: str, exist_ok: bool) -> None:
        parts = [part for part in collapsed[len(mount.virtual_path) :].split("/") if part]
        missing = 0
        holder = mount.root
        for part in parts:
            child = holder.children.get(part)
            if child is None:
                missing += 1
                continue
            if not child.is_dir:
                _raise("not_dir", collapsed)
            holder = child
        mount.charge_write(collapsed, missing * DIRECTORY_WRITE_BYTES)
        holder = mount.root
        for part in parts:
            child = holder.children.get(part)
            if child is None:
                child = _Node(directory=True, mtime=self.mtime)
                holder.children[part] = child
            holder = child if child.is_dir else holder
        if not exist_ok and missing == 0:
            _raise("exists", collapsed)

    def iterdir(self, path: Any) -> list[str]:
        mount, _relative, collapsed = self._mount_for(path)
        node = _walk_required(mount, collapsed)
        if not node.is_dir:
            _raise("not_dir", collapsed)
        mount.charge_memory(128 * (len(node.children) + 1))
        return sorted(node.children)

    def unlink(self, path: Any, *, missing_ok: bool = False) -> None:
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        if collapsed == mount.virtual_path:
            _raise("permission", collapsed)
        parent, name = _split(collapsed)
        holder = _walk_required(mount, parent) if parent else mount.root
        if holder is None or not holder.is_dir:
            if missing_ok:
                return
            _raise("not_found", collapsed)
        node = holder.children.get(name)
        if node is None:
            if missing_ok:
                return
            _raise("not_found", collapsed)
        if node.is_dir:
            _raise("is_dir", collapsed)
        del holder.children[name]

    def rmdir(self, path: Any) -> None:
        mount, _relative, collapsed = self._mount_for(path)
        if not mount.writable:
            _raise("read_only", collapsed)
        if collapsed == mount.virtual_path:
            _raise("permission", collapsed)
        parent, name = _split(collapsed)
        holder = _walk_required(mount, parent) if parent else mount.root
        node = holder.children.get(name) if holder.is_dir else None
        if node is None:
            _raise("not_found", collapsed)
        if not node.is_dir:
            _raise("not_dir", collapsed)
        if node.children:
            raise OSError(39, f"Directory not empty: {collapsed!r}")
        del holder.children[name]

    def rename(self, src: Any, dst: Any) -> None:
        src_mount, _src_rel, src_path = self._mount_for(src)
        dst_mount, _dst_rel, dst_path = self._mount_for(dst)
        if src_mount is not dst_mount:
            raise OSError(18, f"Invalid cross-device link: {src_path!r} -> {dst_path!r}")
        if not src_mount.writable:
            _raise("read_only", src_path)
        if src_path == src_mount.virtual_path or dst_path == dst_mount.virtual_path:
            _raise("permission", src_path if src_path == src_mount.virtual_path else dst_path)
        src_parent, src_name = _split(src_path)
        dst_parent, dst_name = _split(dst_path)
        _check_name(dst_name, dst_path)
        source = _walk_rename(src_mount, src_path, src_path, dst_path)
        holder = (
            _walk_rename(src_mount, dst_parent, src_path, dst_path)
            if dst_parent
            else src_mount.root
        )
        if not holder.is_dir:
            _raise("not_dir", dst_parent)
        if dst_name in holder.children:
            existing = holder.children[dst_name]
            if existing.is_dir and not source.is_dir:
                _raise("is_dir", dst_path)
            if existing.is_dir and source.is_dir and existing.children:
                raise OSError(39, f"Directory not empty: {src_path!r} -> {dst_path!r}")
            if not existing.is_dir and source.is_dir:
                _raise("not_dir", dst_path)
        src_holder = _walk_required(src_mount, src_parent) if src_parent else src_mount.root
        if src_holder.is_dir:
            src_holder.children.pop(src_name, None)
        holder.children[dst_name] = source

    # -- scans
    def scan(
        self, path: Any, *, max_depth: int | None = None
    ) -> list[tuple[str, bool, bool, bool]]:
        """``(relative path, is_dir, is_file, is_symlink)``, the directory and everything below."""
        mount, _relative, collapsed = self._mount_for(path)
        node = _walk_required(mount, collapsed)
        if not node.is_dir:
            _raise("not_dir", collapsed)
        entries: list[tuple[str, bool, bool, bool]] = [("", True, False, False)]
        visits = 0

        def walk_dir(directory: _Node, prefix: str, depth: int) -> None:
            nonlocal visits
            for name in sorted(directory.children):
                visits += 1
                if visits > MAX_SCAN_VISITS:
                    raise RuntimeError(
                        f"directory scan examined more than {MAX_SCAN_VISITS} entries"
                    )
                child = directory.children[name]
                relative = f"{prefix}{name}"
                if child.is_dir:
                    entries.append((relative, True, False, False))
                    if max_depth is None or depth + 1 < max_depth:
                        walk_dir(child, f"{relative}/", depth + 1)
                else:
                    entries.append((relative, False, True, False))

        walk_dir(node, "", 0)
        mount.charge_memory(128 * len(entries))
        return entries

    # -- helpers
    def _total_bytes(self, mount: Mount) -> int:
        total = 0
        pending: list[_Node] = [mount.root]
        while pending:
            node = pending.pop()
            if node.is_dir:
                pending.extend(node.children.values())
            else:
                total += len(node.content)
        return total


def _copy_tree(node: _Node) -> _Node:
    """A deep copy of one in-memory tree, for the overlay a feed starts from."""
    clone = _Node(directory=node.is_dir, content=node.content, mode=node.mode, mtime=node.mtime)
    clone.children = {name: _copy_tree(child) for name, child in node.children.items()}
    return clone


# -- the accessor the modules use -------------------------------------------


def session_fs(interp: Any) -> VirtualFS:
    """The session's filesystem, or an empty one that denies every path.

    The core installs the session's mounts on ``interp.fs`` (the ``feed_run(mount=…)`` /
    ``checkout(os_policy=…)`` hook); until something does, the table is empty and every path is
    denied, which is the reference's documented default.
    """
    filesystem = getattr(interp, "fs", None)
    if filesystem is None:
        filesystem = VirtualFS()
        interp.fs = filesystem
    return filesystem


# -- path handling ----------------------------------------------------------


def _as_mounts(mounts: Any) -> list[Mount]:
    if mounts is None:
        return []
    if isinstance(mounts, Mount):
        return [mounts]
    return list(mounts)


def _path_text(path: Any) -> str:
    """A path argument as text: ``str``, strict-UTF-8 ``bytes``, or a sandbox ``Path``."""
    if isinstance(path, str):
        return path
    if isinstance(path, bytes):
        try:
            return path.decode("utf-8")
        except UnicodeDecodeError:
            raise ValueError("can't decode bytes path as UTF-8") from None
    spelling = getattr(path, "spelling", None)
    if isinstance(spelling, str):
        return spelling
    raise TypeError(f"expected str, bytes or os.PathLike object, not {type(path).__name__}")


def _check_limits(text: str) -> None:
    """The length and depth caps, measured as sent, before anything collapses them."""
    if "\0" in text:
        raise ValueError("embedded null byte")
    if len(text.encode()) > MAX_PATH_BYTES:
        raise _too_long(text)
    parts = [part for part in text.split("/") if part]
    if len(parts) > MAX_COMPONENTS:
        raise _too_long(text)
    for part in parts:
        if len(part.encode()) > MAX_NAME_BYTES:
            raise _too_long(text)


def _collapse(text: str) -> str:
    parts: list[str] = []
    for part in text.split("/"):
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    return "/" + "/".join(parts)


def _split(collapsed: str) -> tuple[str, str]:
    head, _, tail = collapsed.rpartition("/")
    return (head or "/"), tail


def _check_name(name: str, path: str) -> None:
    if "\\" in name or name.startswith(_FORBIDDEN_PREFIX):
        _raise("permission", path)


def _walk(mount: Mount, relative: str, collapsed: str, *, quiet: bool = False) -> _Node | None:
    node: _Node = mount.root
    for part in [piece for piece in relative.split("/") if piece]:
        if not node.is_dir:
            return None if quiet else _raise("not_dir", collapsed)
        child = node.children.get(part)
        if child is None:
            return None if quiet else _raise("not_found", collapsed)
        node = child
    return node


def _walk_required(mount: Mount, collapsed: str) -> _Node:
    relative = collapsed[len(mount.virtual_path) :].lstrip("/")
    node = _walk(mount, relative, collapsed)
    assert node is not None
    return node


def _walk_rename(mount: Mount, collapsed: str, src: str, dst: str) -> _Node:
    """``rename``'s lookup: CPython names both ends when either one is missing."""
    node = _walk(mount, collapsed[len(mount.virtual_path) :].lstrip("/"), collapsed, quiet=True)
    if node is None:
        raise FileNotFoundError(2, f"No such file or directory: {src!r} -> {dst!r}")
    return node


# -- open() and the file objects --------------------------------------------

#: The characters ``open()`` accepts in a mode string, and the actions among them.
_MODE_CHARS = frozenset("rwaxbt+")
_ACTIONS = frozenset("rwax")


class UnsupportedOperation(OSError, ValueError):
    """``io.UnsupportedOperation``: an ``OSError`` and a ``ValueError``, as CPython defines it."""


def parse_mode(mode: str) -> tuple[str, bool]:
    """``(action, binary)`` for a mode string, or the ``ValueError`` refusing it."""
    if not mode:
        raise ValueError(
            "Must have exactly one of create/read/write/append mode and at most one plus"
        )
    for char in mode:
        if char not in _MODE_CHARS:
            raise ValueError(f"invalid mode: {mode!r}")
    actions = [char for char in mode if char in _ACTIONS]
    if len(actions) > 1:
        raise ValueError("must have exactly one of create/read/write/append mode")
    if "+" in mode:
        raise ValueError("update modes ('+') are not yet supported")
    if "x" in mode:
        raise ValueError("exclusive creation mode is not supported")
    if not actions:
        raise ValueError(
            "Must have exactly one of create/read/write/append mode and at most one plus"
        )
    binary = "b" in mode
    if binary and "t" in mode:
        raise ValueError(f"invalid mode: {mode!r}")
    return actions[0], binary


def _markers(newline: Any) -> tuple[str, ...]:
    """The terminators a text read splits on for this ``newline`` setting."""
    if newline in (None, ""):
        return ("\r\n", "\r", "\n")
    return (newline,)


def _translate_read(text: str, newline: Any) -> str:
    if newline is None:
        return text.replace("\r\n", "\n").replace("\r", "\n")
    return text


def _translate_write(text: str, newline: Any) -> str:
    if newline in (None, "", "\n"):
        return text
    return text.replace("\n", newline)


def _read_size(size: Any) -> int:
    """``read()``'s and ``readline()``'s size argument: ``None`` reads the rest."""
    if size is None:
        return -1
    if not isinstance(size, int):
        raise TypeError(f"'{type(size).__name__}' object cannot be interpreted as an integer")
    return size


class FileObject:
    """``open()``'s stream over one virtual file: no live handle, buffered reads, write-through."""

    __slots__ = (
        "_append",
        "_binary",
        "_byte_pos",
        "_closed",
        "_data",
        "_fs",
        "_loaded",
        "_mode",
        "_name",
        "_newline",
        "_path",
        "_pos",
        "_readable",
        "_text",
        "_writable",
    )

    def __init__(
        self,
        fs: VirtualFS,
        path: str,
        name: Any,
        mode: str,
        *,
        action: str,
        binary: bool,
        newline: Any,
    ) -> None:
        self._fs = fs
        self._name = name
        self._mode = mode
        self._binary = binary
        self._newline = newline
        self._readable = action == "r"
        self._writable = action != "r"
        self._append = action == "a"
        self._closed = False
        self._loaded = False
        self._pos = 0
        self._byte_pos = 0
        self._path = path
        self._text = ""
        self._data = b""
        if action == "r":
            raw = fs.read_bytes(path)
            if binary:
                self._data = raw
            else:
                self._text = _translate_read(raw.decode("utf-8"), newline)
            self._loaded = True

    @classmethod
    def _spawn(cls, *args: Any, **kwargs: Any) -> Any:
        """Build an instance without running ``__init__``, for classes that refuse direct calls."""
        instance = object.__new__(cls)
        FileObject.__init__(instance, *args, **kwargs)
        return instance

    # -- internals
    def _check_open(self) -> None:
        if self._closed:
            raise ValueError("I/O operation on closed file.")

    def _check_readable(self) -> None:
        self._check_open()
        if not self._readable:
            raise UnsupportedOperation("not readable")

    def _check_writable(self, message: str) -> None:
        self._check_open()
        if not self._writable:
            raise UnsupportedOperation(message)

    def _load(self) -> None:
        if self._loaded:
            return
        data = self._fs.read_bytes(self._path)
        self._text = _translate_read(data.decode("utf-8"), self._newline)
        self._loaded = True

    def _text_length(self) -> int:
        if self._readable:
            self._load()
            return len(self._text)
        return len(self._text)

    def _slice(self, size: int) -> str:
        self._load()
        start = min(self._pos, len(self._text))
        stop = len(self._text) if size < 0 else min(start + size, len(self._text))
        chunk = self._text[start:stop]
        if chunk:
            self._pos = start + len(chunk)
            self._byte_pos = len(self._text[: self._pos].encode())
        return chunk

    def _write_bytes(self, payload: bytes) -> None:
        if self._append:
            self._fs.append_bytes(self._path, payload)
            return
        self._fs.write_at(self._path, self._byte_pos, payload)
        self._byte_pos += len(payload)

    # -- the stream surface
    name = property(lambda self: self._name)
    mode = property(lambda self: self._mode)
    closed = property(lambda self: self._closed)
    encoding = property(lambda self: None if self._binary else "utf-8")

    def readable(self) -> bool:
        return self._readable

    def writable(self) -> bool:
        return self._writable

    def seekable(self) -> bool:
        return True

    def close(self) -> None:
        self._closed = True

    def flush(self) -> None:
        self._check_open()

    def __enter__(self) -> Any:
        self._check_open()
        return self

    def __exit__(self, *exc_info: Any) -> None:
        del exc_info
        self.close()

    def __repr__(self) -> str:
        kind = "TextIOWrapper" if not self._binary else "BufferedWriter"
        return f"<_io.{kind} name={self._name!r} mode={self._mode!r}>"

    # -- reading
    def read(self, size: Any = -1) -> Any:
        self._check_readable()
        limit = _read_size(size)
        if limit == 0:
            return b"" if self._binary else ""
        if self._binary:
            self._load_binary()
            start = self._pos
            stop = len(self._data) if limit < 0 else min(start + limit, len(self._data))
            chunk = self._data[start:stop]
            if chunk:
                # A read past the end moves nothing: the position stays where the caller left it.
                self._pos = start + len(chunk)
                self._byte_pos = self._pos
            return chunk
        return self._slice(limit)

    def _load_binary(self) -> None:
        if not self._loaded:
            self._data = self._fs.read_bytes(self._path)
            self._loaded = True

    def readline(self, size: Any = -1) -> Any:
        self._check_readable()
        limit = _read_size(size)
        if self._binary:
            self._load_binary()
            start = self._pos
            stop = len(self._data)
            index = self._data.find(b"\n", start, stop if limit < 0 else min(start + limit, stop))
            end = index + 1 if index >= 0 else (stop if limit < 0 else min(start + limit, stop))
            chunk = self._data[start:end]
            if chunk:
                self._pos = start + len(chunk)
                self._byte_pos = self._pos
            return chunk
        self._load()
        start = self._pos
        end = len(self._text) if limit < 0 else min(start + limit, len(self._text))
        # The earliest terminator ends the line; at one position the longest marker wins, so a
        # ``\r\n`` is never split into a line ending in ``\r`` and an empty one after it.
        first: int | None = None
        width = 0
        for marker in _markers(self._newline):
            index = self._text.find(marker, start, end)
            if index < 0 or index + len(marker) > end:
                continue
            if first is None or index < first:
                first, width = index, len(marker)
            elif index == first and len(marker) > width:
                width = len(marker)
        stop = end if first is None else first + width
        chunk = self._text[start:stop]
        self._pos = start + len(chunk)
        self._byte_pos = len(self._text[: self._pos].encode())
        return chunk

    def readlines(self, hint: Any = -1) -> list[Any]:
        self._check_readable()
        lines: list[Any] = []
        total = 0
        while True:
            line = self.readline()
            if not line:
                return lines
            lines.append(line)
            total += 1 if self._binary else len(line)
            if isinstance(hint, int) and hint > 0 and total >= hint:
                return lines

    def __iter__(self) -> Any:
        self._check_open()
        return self

    def __next__(self) -> Any:
        line = self.readline()
        if not line:
            raise StopIteration
        return line

    # -- writing
    def write(self, data: Any) -> int:
        if self._binary:
            self._check_writable("write")
            if isinstance(data, bytearray):
                data = bytes(data)
            if not isinstance(data, bytes):
                raise TypeError(f"a bytes-like object is required, not {type(data).__name__!r}")
            self._write_bytes(data)
            self._pos += len(data)
            return len(data)
        self._check_writable("not writable")
        if not isinstance(data, str):
            raise TypeError(f"write() argument must be str, not {type(data).__name__}")
        payload = _translate_write(data, self._newline).encode("utf-8")
        self._write_bytes(payload)
        if self._append:
            self._text += data
            self._pos = len(self._text)
        else:
            self._text = self._text[: self._pos] + data + self._text[self._pos + len(data) :]
            self._pos += len(data)
        return len(data)

    def writelines(self, lines: Any) -> None:
        for line in lines:
            self.write(line)

    # -- positioning
    def tell(self) -> int:
        self._check_open()
        return self._pos

    def seek(self, pos: Any, whence: Any = 0) -> int:
        self._check_open()
        if not isinstance(pos, int):
            raise TypeError(f"'{type(pos).__name__}' object cannot be interpreted as an integer")
        if whence not in (0, 1, 2):
            raise ValueError(f"whence value {whence} unsupported")
        if self._binary:
            self._load_binary()
            length = len(self._data)
            target = {0: pos, 1: self._pos + pos, 2: length + pos}[whence]
            if target < 0:
                raise OSError(22, "Invalid argument")
            self._pos = target
            self._byte_pos = target
            return target
        if whence in (1, 2) and pos != 0:
            raise OSError(22, "can't do nonzero cur-relative seeks")
        if whence == 1:
            # ``seek(0, 1)`` is CPython's spelling of ``tell()``.
            return self._pos
        length = self._text_length()
        target = pos if whence == 0 else length
        if target < 0:
            raise OSError(22, "Invalid argument")
        self._pos = target
        self._byte_pos = len(self._text[:target].encode())
        return target


# -- the open() entry point -------------------------------------------------


_OPTION_DEFAULTS = {"buffering": -1, "errors": None, "closefd": True}


def _refuse_type_error(message: str) -> Any:
    from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit

    raise MontyExit(EXCEPTION_CLASSES["TypeError"](message))


def _refuse_value_error(message: str) -> Any:
    from sandbox.rt.exceptions import EXCEPTION_CLASSES, MontyExit

    raise MontyExit(EXCEPTION_CLASSES["ValueError"](message))


def check_open_options(
    buffering: Any, encoding: Any, errors: Any, closefd: Any, opener: Any
) -> None:
    """``open.md``: only ``file``, ``mode`` and ``newline`` are honoured; the rest stay default."""
    for name, value in (("buffering", buffering), ("errors", errors), ("closefd", closefd)):
        if value != _OPTION_DEFAULTS[name]:
            _refuse_type_error(f"'{name}' argument is not yet supported")
    if encoding is not None:
        if not isinstance(encoding, str):
            _refuse_type_error(
                f"open() argument 'encoding' must be str or None, not {type(encoding).__name__}"
            )
        if encoding.lower().replace("-", "").replace("_", "") not in ("utf8", "locale"):
            _refuse_type_error("'encoding' argument is not yet supported")
    if opener is not None:
        _refuse_type_error("'opener' argument is not yet supported")


def open_file(
    interp: Any,
    file: Any,
    mode: Any = "r",
    buffering: Any = -1,
    encoding: Any = None,
    errors: Any = None,
    newline: Any = None,
    closefd: Any = True,
    opener: Any = None,
    classes: dict[str, Any] | None = None,
) -> FileObject:
    """``open()`` itself, for both the builtin and ``io.open``: one implementation, one matrix.

    The core's builtin delegates here (see the P3 core request in the report), so a snippet's
    ``open(...)`` and ``io.open(...)`` cannot drift apart.
    """
    if not isinstance(mode, str):
        kind = "None" if mode is None else type(mode).__name__
        _refuse_type_error(f"open() argument 'mode' must be str, not {kind}")
    try:
        action, binary = parse_mode(mode)
    except ValueError as exc:
        _refuse_value_error(str(exc))
    check_open_options(buffering, encoding, errors, closefd, opener)
    filesystem = session_fs(interp)
    path = filesystem.absolute(file)
    if action == "r":
        filesystem.read_bytes(path)
    else:
        filesystem.create(path, truncate=action == "w")
    if newline is not None and not isinstance(newline, str):
        _refuse_type_error(
            f"open() argument 'newline' must be str or None, not {type(newline).__name__}"
        )
    if binary and newline is not None:
        _refuse_value_error("binary mode doesn't take a newline argument")
    if newline not in (None, "", "\n", "\r", "\r\n"):
        _refuse_value_error(f"illegal newline value: {newline}")
    kind_name = f"{action}{'b' if binary else ''}"
    factory: Any = FileObject._spawn
    if classes is not None:
        # A reader is a reader whatever its mode string; a write picks the binary or the text
        # class, so `open(p, 'w')` is a TextIOWrapper just as `io.open(p, 'w')` is.
        if action == "r":
            chosen = classes["binary"] if binary else classes["read"]
        else:
            chosen = classes["binary_write"] if binary else classes["read"]
        factory = chosen._spawn
    return factory(
        filesystem,
        path,
        file if isinstance(file, str | bytes) else str(file),
        kind_name,
        action=action,
        binary=binary,
        newline=newline,
    )


def open_code(
    interp: Any, path: Any, *, encoding: Any = None, classes: dict[str, Any] | None = None
) -> FileObject:
    """``io.open_code``: ``open(path, 'rb')``, with the encoding argument CPython accepts."""
    if encoding is not None:
        _refuse_type_error(
            f"open_code() argument 'encoding' must be str or None, not {type(encoding).__name__}"
        )
    return open_file(interp, path, "rb", classes=classes)
