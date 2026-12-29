from __future__ import annotations

from ctx.agent.session import MessageEntry, RevertEntry, Session, SnapshotEntry
from ctx.agent.session.rewind import active_revert, message_text, plan_undo, redo, stage_undo
from ctx.protocol.types import AssistantMessage, TextContent, UserMessage


class StubStore:
    def __init__(self) -> None:
        self.captures = 0
        self.restored: list[dict[str, str]] = []

    def capture(self) -> str:
        self.captures += 1
        return f"tree-{self.captures}"

    def restore(self, files):
        self.restored.append(dict(files))
        return sorted(files)


def _session() -> Session:
    return Session("rewind-test", "/tmp", persist=False)


def test_plan_undo_maps_files_to_their_earliest_start_tree():
    session = _session()
    prompt = session.append_message(UserMessage(content="fix the tests"))
    session.append_message(AssistantMessage(content=[TextContent(text="done")]))
    session.append_snapshot("tree-a", "tree-b", ["a.py", "b.py"])
    session.append_snapshot("tree-c", "tree-d", ["b.py", "c.py"])

    plan = plan_undo(session)

    assert plan is not None
    assert plan.target_entry_id == prompt
    assert plan.prompt == "fix the tests"
    assert plan.files == {"a.py": "tree-a", "b.py": "tree-a", "c.py": "tree-c"}


def test_stage_undo_restores_files_and_moves_branch_before_prompt():
    session = _session()
    session.append_message(UserMessage(content="earlier"))
    a1 = session.append_message(AssistantMessage(content=[TextContent(text="ok")]))
    prompt = session.append_message(UserMessage(content="edit two files"))
    session.append_message(AssistantMessage(content=[TextContent(text="edited")]))
    session.append_snapshot("tree-start", "tree-end", ["a.py", "b.py"])
    leaf_before = session.leaf_id
    store = StubStore()

    plan = stage_undo(session, store)

    assert plan is not None and plan.prompt == "edit two files"
    assert store.restored == [{"a.py": "tree-start", "b.py": "tree-start"}]
    branch = session.active_entries
    assert branch[-1].parent_id == a1
    assert all(getattr(e, "id", None) != prompt for e in branch)
    revert = active_revert(session)
    assert isinstance(revert, RevertEntry)
    assert revert.target_id == prompt
    assert revert.previous_leaf_id == leaf_before
    assert revert.snapshot == "tree-1"
    assert revert.files == ["a.py", "b.py"]


def test_redo_restores_files_and_returns_to_the_rewound_branch():
    session = _session()
    session.append_message(UserMessage(content="edit"))
    session.append_message(AssistantMessage(content=[TextContent(text="ok")]))
    session.append_snapshot("tree-start", "tree-end", ["a.py"])
    store = StubStore()
    stage_undo(session, store)
    leaf_after_undo = session.leaf_id

    reverted = redo(session, store)

    assert isinstance(reverted, RevertEntry)
    assert store.restored[-1] == {"a.py": "tree-1"}
    assert session.leaf_id != leaf_after_undo
    assert any(isinstance(e, SnapshotEntry) for e in session.active_entries)
    assert active_revert(session) is None


def test_redo_without_staged_undo_is_a_noop():
    session = _session()
    session.append_message(UserMessage(content="edit"))
    assert redo(session, StubStore()) is None


def test_plan_undo_without_a_prompt_returns_none():
    session = _session()
    session.append_message(AssistantMessage(content=[TextContent(text="only me")]))
    assert plan_undo(session) is None


def test_plan_undo_skips_ctx_injected_messages():
    session = _session()
    prompt = session.append_message(UserMessage(content="real prompt"))
    session.append_message(AssistantMessage(content=[TextContent(text="ok")]))
    session.append_message(
        UserMessage(
            content="<ctx:background-task-completion> task done </ctx:background-task-completion>"
        )
    )
    session.append_snapshot("tree-a", "tree-b", ["a.py"])

    plan = plan_undo(session)

    assert plan is not None
    assert plan.target_entry_id == prompt
    assert plan.prompt == "real prompt"


def test_undo_steps_back_one_prompt_at_a_time_and_redo_walks_forward():
    session = _session()
    for index in range(3):
        session.append_message(UserMessage(content=f"prompt {index}"))
        session.append_message(AssistantMessage(content=[TextContent(text="ok")]))
        session.append_snapshot(f"tree-{index}", f"tree-{index}-end", [f"f{index}.py"])
    store = StubStore()

    for _ in range(3):
        plan = stage_undo(session, store)
        assert plan is not None

    assert not any(
        getattr(getattr(e, "message", None), "role", None) == "user"
        for e in session.active_entries
    )
    assert plan_undo(session) is None

    redos = [redo(session, store) for _ in range(3)]
    assert all(isinstance(item, RevertEntry) for item in redos)
    prompts = [
        message_text(e.message)
        for e in session.active_entries
        if isinstance(e, MessageEntry) and message_text(e.message) is not None
    ]
    assert prompts == ["prompt 0", "prompt 1", "prompt 2"]
