"""Phase P3 mounts: the virtual filesystem, its policies, and the reference case files.

Two layers are checked here. The unit tests drive :class:`sandbox.rt.fs.VirtualFS` directly, where
the mount table, the write policies, the path rules and the ``open()`` matrix live. The sandbox
tests run snippets against a session whose interpreter has a mount installed, which is the same
attribute the core hook sets from ``checkout(...)``/``feed_run(mount=...)`` — see the numbered core
request in ``reports/VTX-86.md``.

The last group replays the reference's own case files, with the ``/mnt`` tree and the ``root``
binding their harness provides (``reff/crates/monty-datatest/src/main.rs``), so a count here is a
count against Monty's corpus rather than against this port's expectations.
"""

from __future__ import annotations

from typing import Any

import pytest
from conftest import RunMonty
from sandbox import Monty, MontyRuntimeError
from sandbox.rt import fs as vfs

# -- trees and sessions -----------------------------------------------------


def _file(content: bytes, mode: int = 0o644) -> vfs._Node:
    return vfs._Node(directory=False, content=content, mode=mode, mtime=1.0)


def _dir() -> vfs._Node:
    return vfs._Node(directory=True, mtime=1.0)


def _mnt_tree() -> vfs._Node:
    """The ``mount-fs`` fixture tree: hello.txt, empty.txt, data.bin and subdir/..."""
    root = _dir()
    root.children["hello.txt"] = _file(b"hello world\n")
    root.children["empty.txt"] = _file(b"")
    root.children["data.bin"] = _file(b"\x00\x01\x02\x03")
    root.children["readonly.txt"] = _file(b"readonly content")
    root.children["subdir"] = _dir()
    root.children["subdir"].children["nested.txt"] = _file(b"nested content")
    root.children["subdir"].children["deep"] = _dir()
    root.children["subdir"].children["deep"].children["file.txt"] = _file(b"deep file")
    return root


def _virtual_tree() -> vfs._Node:
    """The ``/virtual`` fixture tree the ``pathlib__os`` case file expects."""
    root = _dir()
    root.children["file.txt"] = _file(b"hello world\n")
    root.children["data.bin"] = _file(b"\x00\x01\x02\x03")
    root.children["empty.txt"] = _file(b"")
    root.children["readonly.txt"] = _file(b"readonly", 0o444)
    root.children["subdir"] = _dir()
    root.children["subdir"].children["nested.txt"] = _file(b"nested content")
    root.children["subdir"].children["deep"] = _dir()
    root.children["subdir"].children["deep"].children["file.txt"] = _file(b"deep")
    return root


def _mounted(
    session: Any,
    *,
    tree: vfs._Node | None = None,
    virtual_path: str = "/mnt",
    mode: str = vfs.OVERLAY,
) -> None:
    """Install a mount the way the core hook does, before the next feed reads it."""
    session.feed_run("pass")
    session._interp.fs = vfs.VirtualFS(
        [vfs.Mount(virtual_path, mode, tree=tree if tree is not None else _mnt_tree())],
        cwd=virtual_path,
    )


@pytest.fixture
def mounted() -> Any:
    """A session with the reference's ``/mnt`` mount, cwd and ``root`` binding."""
    with Monty() as pool, pool.checkout() as session:
        _mounted(session)
        session.feed_run("from pathlib import Path\nroot = Path('/mnt')")
        yield session


# -- the filesystem unit layer ----------------------------------------------


def test_no_mount_denies_every_path() -> None:
    empty = vfs.VirtualFS()
    assert empty.getcwd() == "/"
    for call in (
        lambda: empty.read_bytes("/x"),
        lambda: empty.iterdir("/"),
        lambda: empty.stat("/x"),
        lambda: empty.create("/x"),
        lambda: empty.mkdir("/x"),
        lambda: empty.exists("/x"),
    ):
        with pytest.raises(PermissionError) as exc_info:
            call()
        assert "[Errno 13] Permission denied" in str(exc_info.value)


def test_mount_selects_the_longest_prefix() -> None:
    inner = _dir()
    inner.children["only-inner.txt"] = _file(b"inner")
    filesystem = vfs.VirtualFS(
        [
            vfs.Mount("/data", vfs.OVERLAY, tree=_mnt_tree()),
            vfs.Mount("/data/sub", vfs.OVERLAY, tree=inner),
        ],
        cwd="/data",
    )
    assert filesystem.read_bytes("/data/sub/only-inner.txt") == b"inner"
    with pytest.raises(FileNotFoundError):
        filesystem.read_bytes("/data/only-inner.txt")


def test_duplicate_virtual_paths_are_refused() -> None:
    filesystem = vfs.VirtualFS([vfs.Mount("/data", vfs.OVERLAY, tree=_dir())])
    with pytest.raises(ValueError) as exc_info:
        filesystem.add_mount(vfs.Mount("/data", vfs.OVERLAY, tree=_dir()))
    assert "distinct virtual paths" in str(exc_info.value)


def test_read_only_mount_refuses_every_write() -> None:
    filesystem = vfs.VirtualFS([vfs.Mount("/ro", vfs.READ_ONLY, tree=_mnt_tree())], cwd="/ro")
    assert filesystem.read_bytes("/ro/hello.txt") == b"hello world\n"
    for call in (
        lambda: filesystem.write_bytes("/ro/new.txt", b"x"),
        lambda: filesystem.create("/ro/new.txt"),
        lambda: filesystem.mkdir("/ro/newdir"),
        lambda: filesystem.unlink("/ro/hello.txt"),
        lambda: filesystem.rmdir("/ro/subdir"),
        lambda: filesystem.rename("/ro/hello.txt", "/ro/moved.txt"),
    ):
        with pytest.raises(PermissionError) as exc_info:
            call()
        assert "[Errno 30] Read-only file system" in str(exc_info.value)


def test_read_write_mount_accepts_writes() -> None:
    filesystem = vfs.VirtualFS([vfs.Mount("/rw", vfs.READ_WRITE, tree=_dir())], cwd="/rw")
    filesystem.write_bytes("/rw/a.txt", b"one")
    filesystem.append_bytes("/rw/a.txt", b" two")
    assert filesystem.read_bytes("/rw/a.txt") == b"one two"
    filesystem.mkdir("/rw/nested/deep", parents=True)
    filesystem.rename("/rw/a.txt", "/rw/nested/b.txt")
    assert filesystem.read_bytes("/rw/nested/b.txt") == b"one two"


def test_paths_cannot_escape_the_mount() -> None:
    filesystem = vfs.VirtualFS(
        [vfs.Mount("/data/sub", vfs.OVERLAY, tree=_mnt_tree())], cwd="/data/sub"
    )
    with pytest.raises(PermissionError):
        filesystem.read_bytes("/data/sub/../../etc/passwd")
    with pytest.raises(PermissionError):
        filesystem.read_bytes("/etc/passwd")
    # `..` collapses lexically, so it names the mount root and nothing above it
    assert filesystem.exists("/data/sub/../sub/hello.txt")


def test_path_rules_and_limits() -> None:
    filesystem = vfs.VirtualFS([vfs.Mount("/mnt", vfs.OVERLAY, tree=_mnt_tree())], cwd="/mnt")
    assert filesystem.normalize("subdir/./nested.txt") == "/mnt/subdir/nested.txt"
    with pytest.raises(ValueError) as exc_info:
        filesystem.normalize("/mnt/a\0b")
    assert "embedded null byte" in str(exc_info.value)
    with pytest.raises(OSError) as exc_info:
        filesystem.normalize("/mnt/" + "a" * 5000)
    assert "[Errno 36] File name too long" in str(exc_info.value)
    with pytest.raises(OSError):
        filesystem.normalize("/mnt/" + "/".join("a" for _ in range(70)))
    with pytest.raises(PermissionError):
        filesystem.read_bytes("/mnt/a\\b.txt")


def test_rename_across_mounts_is_a_cross_device_error() -> None:
    filesystem = vfs.VirtualFS(
        [vfs.Mount("/a", vfs.OVERLAY, tree=_mnt_tree()), vfs.Mount("/b", vfs.OVERLAY, tree=_dir())]
    )
    with pytest.raises(OSError) as exc_info:
        filesystem.rename("/a/hello.txt", "/b/hello.txt")
    assert "[Errno 18] Invalid cross-device link" in str(exc_info.value)


def test_scan_lists_the_subtree() -> None:
    filesystem = vfs.VirtualFS([vfs.Mount("/mnt", vfs.OVERLAY, tree=_mnt_tree())], cwd="/mnt")
    layout = {path for path, *_ in filesystem.scan("/mnt")}
    assert {"", "hello.txt", "subdir", "subdir/nested.txt", "subdir/deep"} <= layout
    assert ("subdir/deep/file.txt", False, True, False) in filesystem.scan("/mnt")


# -- the modules over the filesystem ---------------------------------------


def test_open_reads_through_a_mount(mounted: Any) -> None:
    assert mounted.feed_run("import io\nio.open(root / 'hello.txt').read()") == "hello world\n"
    assert mounted.feed_run("import io\nio.open(root / 'data.bin', 'rb').read()") == (
        b"\x00\x01\x02\x03"
    )


def test_open_writes_and_appends_through_a_mount(mounted: Any) -> None:
    assert (
        mounted.feed_run(
            "import io\n"
            "w = io.open(root / 'out.txt', 'w')\n"
            "w.write('alpha')\n"
            "w.write('\\nβ')\n"
            "w.close()\n"
            "a = io.open(root / 'out.txt', 'a')\n"
            "a.write('!')\n"
            "a.close()\n"
            "(root / 'out.txt').read_text()"
        )
        == "alpha\nβ!"
    )


def test_open_refusals_are_the_documented_ones(mounted: Any) -> None:
    for call, exc_type, message in (
        ("io.open(root / 'hello.txt', 'r+')", "ValueError", "update modes ('+')"),
        ("io.open(root / 'hello.txt', 'x')", "ValueError", "exclusive creation mode"),
        ("io.open(root / 'hello.txt', 'rw')", "ValueError", "exactly one of create"),
        ("io.open(root / 'hello.txt', 'z')", "ValueError", "invalid mode: 'z'"),
        ("io.open(root / 'hello.txt', buffering=0)", "TypeError", "'buffering' argument"),
        ("io.open(root / 'hello.txt', encoding=123)", "TypeError", "must be str or None"),
        ("io.open(root / 'missing.txt')", "FileNotFoundError", "No such file or directory"),
        ("io.open(root, 'r')", "IsADirectoryError", "Is a directory"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(f"import io\n{call}")
        assert exc_info.value.exc_type == exc_type, call
        assert message in str(exc_info.value), call


def test_open_file_surface(mounted: Any) -> None:
    assert mounted.feed_run(
        "import io\n"
        "f = io.open(root / 'hello.txt')\n"
        "(str(type(f)), f.mode, f.readable(), f.writable(), f.seekable(), f.name)"
    ) == ("<class '_io.TextIOWrapper'>", "r", True, False, True, "/mnt/hello.txt")
    assert mounted.feed_run(
        "import io\n"
        "f = io.open(root / 'hello.txt')\n"
        "f.read(5)\n"
        "pos = f.tell()\n"
        "f.seek(0)\n"
        "(pos, f.readline(), f.readlines())"
    ) == (5, "hello world\n", [])
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("import io\nf = io.open(root / 'hello.txt')\nf.close()\nf.read()")
    assert exc_info.value.exc_type == "ValueError"
    assert str(exc_info.value) == "ValueError: I/O operation on closed file."


def test_open_mode_violations_raise_unsupported_operation(mounted: Any) -> None:
    for call, message in (
        ("io.open(root / 'hello.txt', 'w').read()", "not readable"),
        ("io.open(root / 'hello.txt', 'r').write('x')", "not writable"),
        ("io.open(root / 'hello.txt', 'rb').write(b'x')", "write"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(f"import io\n{call}")
        assert exc_info.value.exc_type == "UnsupportedOperation", call
        assert str(exc_info.value) == f"UnsupportedOperation: {message}", call


def test_os_answers_from_the_mounts(mounted: Any) -> None:
    assert mounted.feed_run("import os\nos.getcwd()") == "/mnt"
    assert mounted.feed_run("import os\nsorted(os.listdir('.'))") == [
        "data.bin",
        "empty.txt",
        "hello.txt",
        "readonly.txt",
        "subdir",
    ]
    assert mounted.feed_run("import os\nos.stat('hello.txt').st_size") == 12
    assert mounted.feed_run("import os\nos.stat('hello.txt').st_mtime") == 1.0
    assert mounted.feed_run(
        "import os\n"
        "os.mkdir('made')\n"
        "os.rename('hello.txt', 'moved.txt')\n"
        "os.remove('moved.txt')\n"
        "sorted(os.listdir('.'))"
    ) == ["data.bin", "empty.txt", "made", "readonly.txt", "subdir"]
    touched = mounted.feed_run("import os\nos.chdir('subdir')\nos.getcwd()")
    assert touched == "/mnt/subdir"


def test_os_path_predicates_read_the_mounts(mounted: Any) -> None:
    assert mounted.feed_run(
        "import os.path\n"
        "(os.path.exists('hello.txt'), os.path.isfile('hello.txt'), "
        "os.path.isdir('subdir'), os.path.exists('nope'), os.path.getsize('hello.txt'))"
    ) == (True, True, True, False, 12)


def test_pathlib_reads_and_writes_through_the_mount(mounted: Any) -> None:
    assert mounted.feed_run(
        "import pathlib\n"
        "p = pathlib.Path('/mnt/subdir/deep/file.txt')\n"
        "(p.read_text(), p.name, p.stem, p.suffix, str(p.parent), p.is_file())"
    ) == ("deep file", "file.txt", "file", ".txt", "/mnt/subdir/deep", True)
    assert (
        mounted.feed_run(
            "import pathlib\n"
            "pathlib.Path('/mnt/written.txt').write_text('via pathlib')\n"
            "pathlib.Path('/mnt/written.txt').read_text()"
        )
        == "via pathlib"
    )
    assert mounted.feed_run(
        "import pathlib\nsorted(p.name for p in pathlib.Path('/mnt/subdir').iterdir())"
    ) == ["deep", "nested.txt"]


def test_pathlib_open_matches_open(mounted: Any) -> None:
    assert (
        mounted.feed_run(
            "import pathlib\n"
            "def read_it():\n"
            "    with (pathlib.Path('/mnt/hello.txt')).open() as f:\n"
            "        return f.read()\n"
            "read_it()"
        )
        == "hello world\n"
    )
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("import pathlib\n(pathlib.Path('/mnt/hello.txt')).open('r+')")
    assert exc_info.value.exc_type == "ValueError"


def test_path_walk_yields_each_directory_once_top_down(mounted: Any) -> None:
    assert mounted.feed_run("[(str(path), dirs, files) for path, dirs, files in root.walk()]") == [
        ("/mnt", ["subdir"], ["data.bin", "empty.txt", "hello.txt", "readonly.txt"]),
        ("/mnt/subdir", ["deep"], ["nested.txt"]),
        ("/mnt/subdir/deep", [], ["file.txt"]),
    ]


def test_path_walk_is_a_generator_of_paths(mounted: Any) -> None:
    """The iterator is its own ``__iter__``, is typed ``generator``, and stops once."""
    assert mounted.feed_run(
        "walker = root.walk()\n"
        "first = walker.__next__()\n"
        "rest = list(walker)\n"
        "(walker.__iter__() is walker, type(walker).__name__, "
        "repr(walker).startswith('<generator object Path.walk at 0x'), "
        "isinstance(first[0], Path), str(first[0]), len(rest), next(walker, None) is None)"
    ) == (True, "generator", True, True, "/mnt", 2, True)


def test_path_walk_bottom_up_yields_children_before_their_parent(mounted: Any) -> None:
    assert mounted.feed_run("[str(path) for path, _, _ in root.walk(top_down=False)]") == [
        "/mnt/subdir/deep",
        "/mnt/subdir",
        "/mnt",
    ]


def test_path_walk_pruning_reads_dirnames_back(mounted: Any) -> None:
    """Pruning the yielded ``dirnames`` is what the next step descends into, as in CPython."""
    assert mounted.feed_run(
        "seen = []\n"
        "for path, dirs, files in root.walk():\n"
        "    seen.append(str(path))\n"
        "    dirs.remove('subdir')\n"
        "seen"
    ) == ["/mnt"]
    assert mounted.feed_run(
        "seen = []\n"
        "for path, dirs, files in root.walk():\n"
        "    seen.append(str(path))\n"
        "    if str(path) == '/mnt':\n"
        "        dirs.clear()\n"
        "        dirs.append('./subdir')\n"
        "seen"
    ) == ["/mnt", "/mnt/subdir", "/mnt/subdir/deep"]
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("for path, dirs, files in root.walk():\n    dirs[:] = [1]")
    assert exc_info.value.exc_type == "TypeError"
    assert str(exc_info.value) == 'TypeError: can only concatenate str (not "int") to str'


def test_path_walk_reports_listing_errors_to_on_error(mounted: Any) -> None:
    assert mounted.feed_run(
        "seen = []\n"
        "list((root / 'nope').walk(on_error=seen.append))\n"
        "[(type(e).__name__, str(e)) for e in seen]"
    ) == [("FileNotFoundError", "[Errno 2] No such file or directory: '/mnt/nope'")]
    # A name added to `dirnames` is looked up in the scan; one that is not a directory there
    # is reported with the spelling the walk would have yielded.
    assert mounted.feed_run(
        "seen = []\n"
        "for path, dirs, files in root.walk(on_error=seen.append):\n"
        "    if str(path) == '/mnt':\n"
        "        dirs[:] = ['subdir', 'hello.txt', 'nope']\n"
        "[(type(e).__name__, str(e)) for e in seen]"
    ) == [
        ("NotADirectoryError", "[Errno 20] Not a directory: '/mnt/hello.txt'"),
        ("FileNotFoundError", "[Errno 2] No such file or directory: '/mnt/nope'"),
    ]
    # With no `on_error` the reference drops the error and the walk answers nothing
    # (`ScanEffect::absorbs` in `crates/monty/src/types/dir_scan.rs`).
    assert mounted.feed_run("list((root / 'nope').walk())") == []


def test_path_walk_refuses_reentry_from_on_error(mounted: Any) -> None:
    """A step is in progress while ``on_error`` runs, as on a running generator."""
    assert mounted.feed_run(
        "seen = []\n"
        "def err(error):\n"
        "    seen.append(type(error).__name__)\n"
        "    try:\n"
        "        next(walker)\n"
        "    except ValueError as reentry:\n"
        "        seen.append(str(reentry))\n"
        "walker = root.walk(on_error=err)\n"
        "first = next(walker)\n"
        "first[1][:] = ['nope']\n"
        "next(walker, None)\n"
        "seen"
    ) == ["FileNotFoundError", "generator already executing"]


def test_path_walk_names_its_arguments_as_the_reference_does(mounted: Any) -> None:
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("root.walk(foo=1)")
    assert str(exc_info.value) == "TypeError: Path.walk() got an unexpected keyword argument 'foo'"
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("root.walk(1, 2, 3, 4)")
    assert (
        str(exc_info.value)
        == "TypeError: Path.walk() takes from 1 to 4 positional arguments but 5 were given"
    )


def test_path_glob_matches_wildcards_and_classes(mounted: Any) -> None:
    """`*`, `?` and `[...]` match one segment; hidden files are not special."""
    globbed = "sorted(p.name for p in root.glob({}))"
    assert mounted.feed_run(globbed.format("'*.txt'")) == [
        "empty.txt",
        "hello.txt",
        "readonly.txt",
    ]
    assert mounted.feed_run(globbed.format("'[eh]*.txt'")) == ["empty.txt", "hello.txt"]
    assert mounted.feed_run(globbed.format("'[!eh]*.txt'")) == ["readonly.txt"]
    assert mounted.feed_run(globbed.format("'?mpty.*'")) == ["empty.txt"]
    assert mounted.feed_run(globbed.format("'*.TXT'")) == []
    assert mounted.feed_run(globbed.format("'*.TXT', case_sensitive=False")) == [
        "empty.txt",
        "hello.txt",
        "readonly.txt",
    ]
    assert mounted.feed_run(globbed.format("'HELLO.TXT', case_sensitive=False")) == ["hello.txt"]


def test_path_glob_nests_and_a_trailing_slash_selects_directories(mounted: Any) -> None:
    assert mounted.feed_run("sorted(str(p) for p in root.glob('*/'))") == ["/mnt/subdir"]
    assert mounted.feed_run("sorted(str(p) for p in root.glob('subdir/*'))") == [
        "/mnt/subdir/deep",
        "/mnt/subdir/nested.txt",
    ]
    assert mounted.feed_run("sorted(str(p) for p in root.glob('*/*/*'))") == [
        "/mnt/subdir/deep/file.txt"
    ]
    assert mounted.feed_run("sorted(str(p) for p in root.glob('*/*/'))") == ["/mnt/subdir/deep"]
    assert mounted.feed_run("sorted(str(p) for p in root.glob('subdir/deep/file.txt'))") == [
        "/mnt/subdir/deep/file.txt"
    ]
    # A trailing slash asks for a directory, so a file of that name matches nothing.
    assert mounted.feed_run("sorted(str(p) for p in root.glob('hello.txt/'))") == []
    assert mounted.feed_run("sorted(str(p) for p in root.glob('subdir/'))") == ["/mnt/subdir"]


def test_path_glob_recurses_with_a_double_star(mounted: Any) -> None:
    assert mounted.feed_run("sorted(str(p) for p in root.glob('**/'))") == [
        "/mnt",
        "/mnt/subdir",
        "/mnt/subdir/deep",
    ]
    assert mounted.feed_run("sorted(str(p) for p in root.glob('**/*.txt'))") == [
        "/mnt/empty.txt",
        "/mnt/hello.txt",
        "/mnt/readonly.txt",
        "/mnt/subdir/deep/file.txt",
        "/mnt/subdir/nested.txt",
    ]
    assert mounted.feed_run("sorted(str(p) for p in root.glob('subdir/**'))") == [
        "/mnt/subdir",
        "/mnt/subdir/deep",
        "/mnt/subdir/deep/file.txt",
        "/mnt/subdir/nested.txt",
    ]
    assert mounted.feed_run("sorted(p.name for p in root.rglob('*.txt'))") == [
        "empty.txt",
        "file.txt",
        "hello.txt",
        "nested.txt",
        "readonly.txt",
    ]
    assert mounted.feed_run("sorted(str(p) for p in root.rglob('deep'))") == ["/mnt/subdir/deep"]


def test_path_glob_keeps_the_receivers_spelling(mounted: Any) -> None:
    """A leading `..` matches through the filesystem and keeps its spelling in the result."""
    assert mounted.feed_run("sorted(str(p) for p in root.glob('subdir/../hello.txt'))") == [
        "/mnt/subdir/../hello.txt"
    ]
    assert mounted.feed_run("sorted(str(p) for p in (root / 'subdir').glob('../*.bin'))") == [
        "/mnt/subdir/../data.bin"
    ]
    assert mounted.feed_run("sorted(p.name for p in (root / 'subdir').glob('*'))") == [
        "deep",
        "nested.txt",
    ]
    assert mounted.feed_run("next(root.glob('hello.*')) == root / 'hello.txt'") is True


def test_path_glob_is_a_list_iterator_of_paths(mounted: Any) -> None:
    """`docs/limitations/pathlib.md`: not lazy, and typed `list_iterator`."""
    assert mounted.feed_run(
        "matches = root.glob('*')\n"
        "(type(matches).__name__, matches.__iter__() is matches, "
        "all(isinstance(p, Path) for p in matches))"
    ) == ("list_iterator", True, True)


def test_path_glob_refuses_the_patterns_the_reference_refuses(mounted: Any) -> None:
    for pattern, expected in (
        ("''", "ValueError: Unacceptable pattern: ''"),
        ("'./'", "ValueError: Unacceptable pattern: './'"),
        ("'/abs'", "NotImplementedError: Non-relative patterns are unsupported"),
        (
            "1",
            "TypeError: _path_splitroot_ex: path should be string, bytes or os.PathLike, not int",
        ),
        ("b'*'", "TypeError: a bytes-like object is required, not 'str'"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(f"root.glob({pattern})")
        assert str(exc_info.value) == expected, pattern
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("root.rglob('/abs')")
    assert str(exc_info.value) == "NotImplementedError: Non-relative patterns are unsupported"
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("root.glob('*', foo=1)")
    assert str(exc_info.value) == "TypeError: Path.glob() got an unexpected keyword argument 'foo'"


def test_path_glob_never_crosses_out_of_the_mounts() -> None:
    """A pattern cannot name a path no mount covers, and never descends into a sibling mount."""
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("pass")
        session._interp.fs = vfs.VirtualFS(
            [
                vfs.Mount("/mnt", vfs.OVERLAY, tree=_mnt_tree()),
                vfs.Mount("/data", vfs.OVERLAY, tree=_mnt_tree()),
            ],
            cwd="/mnt",
        )
        session.feed_run("from pathlib import Path\nroot = Path('/mnt')")
        assert session.feed_run("sorted(str(p) for p in root.glob('**'))") == [
            "/mnt",
            "/mnt/data.bin",
            "/mnt/empty.txt",
            "/mnt/hello.txt",
            "/mnt/readonly.txt",
            "/mnt/subdir",
            "/mnt/subdir/deep",
            "/mnt/subdir/deep/file.txt",
            "/mnt/subdir/nested.txt",
        ]
        # `..` out of the mount reaches the virtual root, which no mount covers.
        assert session.feed_run("list(root.glob('../*'))") == []
        assert session.feed_run("list((root / 'subdir').glob('../../*'))") == []


def test_path_methods_name_themselves_as_the_reference_does(mounted: Any) -> None:
    """CPython's binding errors spell the sandbox class, so `mkdir` must not read `_PathBase`."""
    for call, expected in (
        (
            "root.mkdir(0o777, False, False, 'extra')",
            "TypeError: Path.mkdir() takes from 1 to 4 positional arguments but 5 were given",
        ),
        (
            "root.mkdir(bogus=True)",
            "TypeError: Path.mkdir() got an unexpected keyword argument 'bogus'",
        ),
        (
            "root.mkdir(0o777, True, parents=False)",
            "TypeError: Path.mkdir() got multiple values for argument 'parents'",
        ),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(call)
        assert str(exc_info.value) == expected, call


def test_path_write_and_rename_name_the_argument_or_both_paths(mounted: Any) -> None:
    """`write_text`'s type check and `rename`'s errors carry CPython's own wordings."""
    for call, expected in (
        ("(root / 'hello.txt').write_text(123)", "TypeError: data must be str, not int"),
        (
            "(root / 'hello.txt').write_bytes(123)",
            "TypeError: memoryview: a bytes-like object is required, not 'int'",
        ),
        (
            "(root / 'nope.txt').rename(root / 'new.txt')",
            "FileNotFoundError: [Errno 2] No such file or directory: "
            "'/mnt/nope.txt' -> '/mnt/new.txt'",
        ),
        (
            "(root / 'missing' / 'child').mkdir()",
            "FileNotFoundError: [Errno 2] No such file or directory: '/mnt/missing/child'",
        ),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(call)
        assert str(exc_info.value) == expected, call
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run(
            "(root / 'from_dir').mkdir()\n"
            "(root / 'from_dir' / 'moved.txt').write_text('x')\n"
            "(root / 'to_dir').mkdir()\n"
            "(root / 'to_dir' / 'existing.txt').write_text('x')\n"
            "(root / 'from_dir').rename(root / 'to_dir')"
        )
    assert str(exc_info.value) == (
        "OSError: [Errno 39] Directory not empty: '/mnt/from_dir' -> '/mnt/to_dir'"
    )


def test_os_scandir_lists_one_directory(mounted: Any) -> None:
    assert mounted.feed_run(
        "import os\n[(entry.name, entry.path) for entry in os.scandir(root / 'subdir')]"
    ) == [("deep", "/mnt/subdir/deep"), ("nested.txt", "/mnt/subdir/nested.txt")]
    assert mounted.feed_run(
        "import os\nsorted(entry.path for entry in os.scandir('/mnt/subdir/'))"
    ) == ["/mnt/subdir/deep", "/mnt/subdir/nested.txt"]


def test_os_scandir_is_a_one_pass_closable_iterator(mounted: Any) -> None:
    assert (
        mounted.feed_run(
            "import os\n"
            "it = os.scandir(root)\n"
            "first = next(it).name\n"
            "type(it).__name__\n"
            "it.__iter__() is it"
        )
        is True
    )
    assert mounted.feed_run(
        "import os\n"
        "it = os.scandir(root)\n"
        "next(it)\n"
        "it.close()\n"
        "(list(it), os.scandir('/mnt/subdir').__iter__() is not None)"
    ) == ([], True)
    # The listing was read when the call ran, so a file made while iterating is not seen.
    assert mounted.feed_run(
        "import os\n"
        "it = os.scandir(root)\n"
        "(root / 'during.txt').write_text('x')\n"
        "sorted(entry.name for entry in it)"
    ) == ["data.bin", "empty.txt", "hello.txt", "readonly.txt", "subdir"]
    assert mounted.feed_run(
        "import os\n"
        "with os.scandir('/mnt/subdir') as it:\n"
        "    inside = sorted(entry.name for entry in it)\n"
        "(inside, list(it))"
    ) == (["deep", "nested.txt"], [])


def test_dir_entry_answers_from_the_scan(mounted: Any) -> None:
    assert mounted.feed_run(
        "import os\n"
        "entries = {entry.name: entry for entry in os.scandir(root)}\n"
        "hello = entries['hello.txt']\n"
        "(type(hello).__name__, repr(hello), hello.path, hello.is_file(), hello.is_dir(), "
        "hello.is_symlink(), hello.is_junction(), hello.is_file(follow_symlinks=False), "
        "entries['subdir'].is_dir(), entries['subdir'].is_file())"
    ) == (
        "DirEntry",
        "<DirEntry 'hello.txt'>",
        "/mnt/hello.txt",
        True,
        False,
        False,
        False,
        True,
        True,
        False,
    )
    assert mounted.feed_run(
        "import os\n"
        "entries = {entry.name: entry for entry in os.scandir(root)}\n"
        "hello = entries['hello.txt']\n"
        "(hello.stat().st_size, {hello: 1}[hello], len({hello, entries['subdir'], hello}))"
    ) == (12, 1, 2)


def test_dir_entry_is_read_only_and_path_like(mounted: Any) -> None:
    assert mounted.feed_run(
        "import os\n"
        "hello = next(entry for entry in os.scandir(root) if entry.name == 'hello.txt')\n"
        "(os.fspath(hello), Path(hello) == root / 'hello.txt', "
        "str((root / 'subdir' / 'nested.txt').relative_to("
        "[entry for entry in os.scandir(root) if entry.name == 'subdir'][0])))"
    ) == ("/mnt/hello.txt", True, "nested.txt")
    for call, expected in (
        ("hello.name = 'x'", "AttributeError: readonly attribute"),
        ("hello.foo", "AttributeError: 'posix.DirEntry' object has no attribute 'foo'"),
        ("hello.inode()", "AttributeError: 'posix.DirEntry' object has no attribute 'inode'"),
        ("(root / 'new.txt').write_text(hello)", "TypeError: data must be str, not DirEntry"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(
                "import os\n"
                "hello = next(entry for entry in os.scandir(root) if entry.name == 'hello.txt')\n"
                f"{call}"
            )
        assert str(exc_info.value) == expected, call


def test_os_scandir_argument_and_listing_errors(mounted: Any) -> None:
    for call, expected in (
        (
            "os.scandir(1.5)",
            "TypeError: scandir: path should be string, bytes, os.PathLike, integer or None, "
            "not float",
        ),
        ("os.scandir('a', 'b')", "TypeError: scandir() takes at most 1 argument (2 given)"),
        ("hello.is_dir(True)", "TypeError: is_dir() takes no positional arguments"),
        ("hello.is_dir(x=1)", "TypeError: is_dir() got an unexpected keyword argument 'x'"),
        (
            "os.scandir(root / 'hello.txt')",
            "NotADirectoryError: [Errno 20] Not a directory: '/mnt/hello.txt'",
        ),
        (
            "os.scandir(root / 'nope')",
            "FileNotFoundError: [Errno 2] No such file or directory: '/mnt/nope'",
        ),
        ("os.scandir('')", "FileNotFoundError: [Errno 2] No such file or directory: ''"),
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted.feed_run(
                "import os\n"
                "hello = next(entry for entry in os.scandir(root) if entry.name == 'hello.txt')\n"
                f"{call}"
            )
        assert str(exc_info.value) == expected, call


def test_os_scandir_stops_at_the_mount_it_lists() -> None:
    """A scan lists only the directory it was given, and only through the mounts."""
    with Monty() as pool, pool.checkout() as session:
        session.feed_run("pass")
        session._interp.fs = vfs.VirtualFS(
            [
                vfs.Mount("/mnt", vfs.OVERLAY, tree=_mnt_tree()),
                vfs.Mount("/data", vfs.OVERLAY, tree=_virtual_tree()),
            ],
            cwd="/mnt",
        )
        session.feed_run("import os\nfrom pathlib import Path\nroot = Path('/mnt')")
        assert session.feed_run("sorted(entry.name for entry in os.scandir('/mnt'))") == [
            "data.bin",
            "empty.txt",
            "hello.txt",
            "readonly.txt",
            "subdir",
        ]
        # The second mount lists its own tree, never the first's.
        assert session.feed_run("sorted(entry.name for entry in os.scandir('/data'))") == [
            "data.bin",
            "empty.txt",
            "file.txt",
            "readonly.txt",
            "subdir",
        ]
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("list(os.scandir('/nope'))")
        assert exc_info.value.exc_type == "PermissionError"


def test_os_walk_yields_the_callers_spelling(mounted: Any) -> None:
    """``os.walk`` keeps ``os.path.join`` spellings and yields strings, not ``Path`` objects."""
    assert mounted.feed_run("import os\n[(top, dirs) for top, dirs, _ in os.walk('.')]") == [
        (".", ["subdir"]),
        ("./subdir", ["deep"]),
        ("./subdir/deep", []),
    ]
    assert mounted.feed_run(
        "import os\nwalker = os.walk('/mnt')\n"
        "(walker.__iter__() is walker, repr(walker).startswith('<generator object walk at 0x'))"
    ) == (True, True)
    with pytest.raises(MontyRuntimeError) as exc_info:
        mounted.feed_run("import os\nos.walk('/mnt', foo=1)")
    assert str(exc_info.value) == "TypeError: walk() got an unexpected keyword argument 'foo'"


def test_read_only_mounts_refuse_writes_through_the_modules(mounted_read_only: Any) -> None:
    for call in (
        "import io\nio.open('/ro/x.txt', 'w')",
        "import os\nos.mkdir('/ro/x')",
        "import os\nos.remove('/ro/hello.txt')",
        "import pathlib\npathlib.Path('/ro/x.txt').write_text('x')",
    ):
        with pytest.raises(MontyRuntimeError) as exc_info:
            mounted_read_only.feed_run(call)
        assert exc_info.value.exc_type == "PermissionError", call
        assert "[Errno 30] Read-only file system" in str(exc_info.value), call


@pytest.fixture
def mounted_read_only() -> Any:
    with Monty() as pool, pool.checkout() as session:
        _mounted(session, mode=vfs.READ_ONLY, virtual_path="/ro")
        yield session


# -- the reference case files ----------------------------------------------


def test_overlay_writes_last_one_feed(monty_run: RunMonty) -> None:
    """``filesystem.md``: overlay writes are discarded when the feed ends, not when it starts."""
    with Monty() as pool, pool.checkout() as session:
        _mounted(session)
        changed = "import io\nio.open('/mnt/hello.txt', 'w').write('changed')\n"
        assert session.feed_run(changed + "io.open('/mnt/hello.txt').read()") == "changed"
        assert session.feed_run("import io\nio.open('/mnt/hello.txt').read()") == "hello world\n"
    with Monty() as pool, pool.checkout() as session:
        _mounted(session)
        assert session.feed_run("import io\nio.open('/mnt/hello.txt').read()") == "hello world\n"


def test_feed_run_takes_the_mount() -> None:
    """The public route: a feed handed a mount starts from that mount's own fresh overlay."""
    mount = vfs.Mount("/data", vfs.READ_WRITE, tree=_mnt_tree())
    code = "import io\nio.open('/data/hello.txt', 'w').write('fresh')\n"
    with Monty() as pool, pool.checkout() as session:
        assert session.feed_run(code, mount=mount) == 5
        assert session.feed_run("import io\nio.open('/data/hello.txt').read()", mount=mount) == (
            "fresh"
        )
        # the mount belongs to the feed it was passed to: without one, every path is denied
        with pytest.raises(MontyRuntimeError) as exc_info:
            session.feed_run("open('/data/hello.txt')")
        assert exc_info.value.exc_type == "PermissionError"


#: The reference case files this seam runs whole, with the tree each one needs.
CASE_FILES = [
    ("pathlib__os.py", "/virtual", _virtual_tree),
    ("pathlib__import.py", "/mnt", _mnt_tree),
]

CASE_DIR = "/home/vortex/Desktop/CODEBASE/Projects/Agent/VTX/reff/crates/monty/test_cases"


@pytest.mark.parametrize(("name", "virtual_path", "tree"), CASE_FILES)
def test_reference_case_file_runs_whole(name: str, virtual_path: str, tree: Any) -> None:
    """Monty's own fixture, replayed against the in-memory filesystem at its mount path."""
    import pathlib

    source = pathlib.Path(CASE_DIR, name).read_text(encoding="utf-8")
    with Monty() as pool, pool.checkout() as session:
        _mounted(session, tree=tree(), virtual_path=virtual_path)
        session.feed_run(source)
