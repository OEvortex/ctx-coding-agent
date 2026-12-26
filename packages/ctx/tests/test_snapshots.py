from __future__ import annotations

import time
from pathlib import Path

import pytest
from ctx.core import paths
from ctx.git import snapshots
from ctx.git.snapshots import SnapshotStore


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, SnapshotStore]:
    cfg = tmp_path / ".ctx"
    cfg.mkdir()
    monkeypatch.setattr(paths, "get_config_dir", lambda: cfg)
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.txt").write_text("one\n")
    (work / "sub").mkdir()
    (work / "sub" / "b.txt").write_text("two\n")
    return work, SnapshotStore.for_workspace(work)


def test_capture_diffs_and_restores_modified_files(workspace):
    work, store = workspace
    first = store.capture()
    assert first

    (work / "a.txt").write_text("changed\n")
    (work / "new.txt").write_text("fresh\n")
    second = store.capture()
    assert second and second != first
    assert store.changed_files(first, second) == ["a.txt", "new.txt"]

    store.restore({"a.txt": first, "new.txt": first})
    assert (work / "a.txt").read_text() == "one\n"
    assert not (work / "new.txt").exists()


def test_restore_brings_back_deleted_files(workspace):
    work, store = workspace
    first = store.capture()
    (work / "sub" / "b.txt").unlink()
    second = store.capture()
    assert store.changed_files(first, second) == ["sub/b.txt"]

    store.restore({"sub/b.txt": first})
    assert (work / "sub" / "b.txt").read_text() == "two\n"


def test_ignored_and_git_metadata_files_are_not_snapshotted(workspace):
    work, store = workspace
    (work / ".gitignore").write_text("*.log\n")
    (work / "debug.log").write_text("noise\n")
    (work / ".git").mkdir()
    (work / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    first = store.capture()
    (work / "debug.log").write_text("more noise\n")
    second = store.capture()
    assert first and second
    assert store.changed_files(first, second) == []


def test_store_survives_across_instances(workspace):
    work, store = workspace
    first = store.capture()
    (work / "a.txt").write_text("changed\n")
    other = SnapshotStore.for_workspace(work)
    second = other.capture()
    assert first and second
    assert other.changed_files(first, second) == ["a.txt"]


def test_prune_drops_trees_older_than_window_but_keeps_recent_ones(workspace, monkeypatch):
    work, store = workspace
    first = store.capture()
    (work / "a.txt").write_text("changed\n")
    second = store.capture()
    assert first and second and first != second

    index = store._load_index()
    index["trees"][first] = time.time() - (snapshots.SNAPSHOT_KEEP_DAYS + 1) * 86400
    store._save_index(index)
    monkeypatch.setattr(snapshots, "SNAPSHOT_KEEP_RECENT", 1)

    removed = store.prune()

    assert removed > 0
    trees = store._load_index()["trees"]
    assert first not in trees
    assert second in trees
    store.restore({"a.txt": second})
    assert (work / "a.txt").read_text() == "changed\n"
    with pytest.raises(snapshots.SnapshotError):
        store.restore({"a.txt": first})
    assert (work / "a.txt").read_text() == "changed\n"


def test_prune_removes_workspace_stores_unused_for_a_month(tmp_path, monkeypatch):
    cfg = tmp_path / ".ctx"
    cfg.mkdir()
    monkeypatch.setattr(paths, "get_config_dir", lambda: cfg)
    work_a = tmp_path / "a"
    work_b = tmp_path / "b"
    work_a.mkdir()
    work_b.mkdir()
    (work_a / "a.txt").write_text("a\n")
    (work_b / "b.txt").write_text("b\n")
    store_a = SnapshotStore.for_workspace(work_a)
    store_b = SnapshotStore.for_workspace(work_b)
    store_a.capture()
    store_b.capture()
    stale = time.time() - (snapshots.SNAPSHOT_WORKSPACE_MAX_AGE_DAYS + 1) * 86400
    (store_b.git_dir / "last-used").write_text(str(stale))

    store_a.prune()

    assert store_a.git_dir.exists()
    assert not store_b.git_dir.exists()


def test_snapshots_setting_is_off_by_default():
    from ctx.core.config.schema import Config

    assert Config({}).experimental.snapshots is False
    assert Config({"experimental": {"snapshots": True}}).experimental.snapshots is True
