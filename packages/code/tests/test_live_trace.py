"""A ``run_python`` call as a live job: the view the shell page reads while code runs."""

from __future__ import annotations

import asyncio

from ctx.code.jobs import REGISTRY
from ctx.code.live import KEEP_FINISHED, RunTrace


def cleanup() -> None:
    for job in list(REGISTRY.all()):
        if job.owner == "run_python":
            job.status = "done"  # the registry keeps a running job alive on purpose
            REGISTRY.forget(job)


def test_the_trace_publishes_the_program_as_a_job():
    cleanup()
    trace = RunTrace(label="count lines", code="x = 1\nprint(x)", cell=1)
    job = REGISTRY.get(trace.job.id)
    assert job is not None
    assert job.owner == "run_python"
    assert job.command.startswith("python · count lines")
    text = "\n".join(job.tail(20))
    assert "▸ c1 · count lines · 2 lines" in text
    assert "1 │ x = 1" in text
    assert "2 │ print(x)" in text
    cleanup()


def test_printed_output_and_tool_calls_arrive_as_they_happen():
    cleanup()
    trace = RunTrace(label="work", code="print('hi')", cell=2)
    trace.printed("hi\n")
    trace.tool_call("bash", {"command": "pytest -q"})
    trace.tool_done("bash", 43)
    text = "\n".join(trace.job.tail(20))
    assert "hi" in text
    assert "→ bash(command=pytest -q)" in text
    assert "← bash · 43 chars" in text
    cleanup()


def test_the_footer_shows_the_result_the_model_reads():
    cleanup()
    trace = RunTrace(label="work", code="42", cell=3)
    trace.result("42\nstate: x=int · 1 name, 28 B")
    text = "\n".join(trace.job.tail(20))
    assert "── result (what the model sees) ──" in text
    assert "state: x=int" in text
    cleanup()


def test_finishing_sets_the_status_the_page_draws():
    cleanup()
    trace = RunTrace(label="work", code="1", cell=4)
    trace.finish("done", 73, "12 ms · 2 names")
    assert trace.job.status == "done"
    assert trace.job.exit_code == 0
    assert "✓ c4 done · 73 chars" in trace.job.tail(1)[0]
    assert trace.job.settled.is_set()
    cleanup()


def test_a_stopped_trace_keeps_the_status_the_page_gave_it():
    cleanup()
    trace = RunTrace(label="spin", code="while True: pass", cell=5)
    trace.job.status = "stopped"
    trace.finish("done", 10)
    assert trace.job.status == "stopped"
    cleanup()


def test_stop_reaches_the_registered_callback():
    cleanup()
    trace = RunTrace(label="spin", code="1", cell=6)
    stopped: list[bool] = []
    trace.on_stop(lambda: stopped.append(True))
    trace.stop()
    assert stopped == [True]
    assert "stop requested" in trace.job.tail(1)[0]
    cleanup()


def test_the_roster_keeps_only_the_recent_finished_traces():
    cleanup()
    for index in range(KEEP_FINISHED + 4):
        trace = RunTrace(label=f"run {index}", code="1", cell=index + 1)
        trace.finish("done", 1)
    traces = [job for job in REGISTRY.all() if job.owner == "run_python"]
    assert len(traces) == KEEP_FINISHED
    cleanup()


def test_the_shell_page_snapshot_carries_the_trace():
    from ctx.code.tui.shell import snapshot_from_registry

    cleanup()
    trace = RunTrace(label="live run", code="print('x')", cell=7)
    trace.printed("x\n")
    view = snapshot_from_registry()
    row = view.job(trace.job.id)
    assert row is not None
    assert row.command.startswith("python · live run")
    assert any(line == "x" for line in row.lines)
    cleanup()


def test_the_tool_feeds_the_trace_during_a_run():
    from ctx.agent.tools.base import BaseTool, ToolResult
    from ctx.code.tools.run_python import RunPythonParams, RunPythonTool
    from ctx.core.permissions import PermissionDecision
    from pydantic import BaseModel, Field

    class Params(BaseModel):
        path: str = Field(default="")

    class Read(BaseTool):
        name = "read"
        params = Params

        async def execute(self, params: Params, cancel_event=None) -> ToolResult:
            return ToolResult(success=True, result="<contents>")

    cleanup()
    tool = RunPythonTool()
    tool.tool_source = lambda: [Read()]
    tool.permission = lambda _tool, _args: PermissionDecision.ALLOW
    result = asyncio.run(
        tool.execute(
            RunPythonParams(code="print('go')\ntext = await read(path='a.py')\nlen(text)")
        )
    )
    assert result.success
    job = [job for job in REGISTRY.all() if job.owner == "run_python"][-1]
    text = "\n".join(job.tail(40))
    assert "→ read(path=a.py)" in text
    assert "← read · 10 chars" in text
    assert "── result (what the model sees) ──" in text
    assert "state:" in text
    assert job.status == "done"
    cleanup()
