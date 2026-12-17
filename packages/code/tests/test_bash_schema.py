"""The bash tool's model-facing schema: minimal, and said in one place.

Every character of a tool schema is sent on every request, so a rule that is
written twice (tool description *and* field description, or three times) is
paid for and reads as noise. These tests pin the trimmed shape so the
duplication cannot creep back.
"""

from __future__ import annotations

import dataclasses
import json

from ctx.agent.tools import get_tool_definitions
from ctx.code.tools.bash import BashTool


def _schema() -> tuple[str, dict[str, dict]]:
    definition = get_tool_definitions([BashTool()])[0]
    return definition.description, definition.parameters["properties"]


class TestNoDuplicatedProse:
    def test_the_working_directory_rule_lives_in_its_field_only(self):
        description, fields = _schema()
        assert "cd …" in fields["cwd"]["description"]
        assert "instead of" not in description

    def test_the_action_list_is_not_repeated(self):
        description, fields = _schema()
        assert "status/send_input/kill" not in description
        assert "send_input" in fields["action"]["description"]
        assert "send_input" not in fields["task_id"]["description"]

    def test_there_is_no_terminal_to_promise(self):
        # The sidebar's "terminals" are drawer views of the same j1/j2 jobs;
        # there is no separate id space, so the schema must not offer one.
        description, fields = _schema()
        blob = (description + json.dumps(fields)).lower()
        assert "terminal" not in blob


class TestMinimalButAccurate:
    def test_defaults_survive_the_schema_slimmer_as_prose(self):
        # `_slim_schema` drops JSON-Schema `default`, so the number has to be
        # in the field description or a model cannot know it.
        _, fields = _schema()
        assert "30000" in fields["wait_ms"]["description"]

    def test_the_two_wait_modes_are_disambiguated(self):
        # One number, two readings: a foreground wait that promotes, and 0
        # meaning "block until exit". No second boolean to contradict it.
        _, fields = _schema()
        assert "0 waits for exit" in fields["wait_ms"]["description"]
        assert "carries on as a task" in fields["wait_ms"]["description"]

    def test_send_input_reuses_command_instead_of_a_second_payload_field(self):
        _, fields = _schema()
        assert "background" not in fields
        assert "input" not in fields
        assert "send_input" in fields["command"]["description"]
        assert "send_input" in fields["action"]["description"]

    def test_the_command_requirement_is_stated(self):
        _, fields = _schema()
        assert "required except" in fields["command"]["description"].lower()

    def test_the_routing_hint_survives(self):
        description, _ = _schema()
        for other in ("read", "search", "apply_patch", "web"):
            assert other in description

    def test_the_whole_definition_stays_small(self):
        description, fields = _schema()
        size = len(description) + len(json.dumps(fields))
        assert size <= 1200, f"bash schema grew to {size} chars"


class TestCwdRuleInThePrompt:
    def test_the_rule_renders_into_the_tool_usage_section(self):
        # A field description alone did not stop models prefixing `cd … &&`:
        # the rule also lives in the system prompt, via prompt_guidelines.
        from ctx.agent.prompts.tooling import build_tool_guidelines_section

        section = build_tool_guidelines_section([BashTool()])
        assert "`cwd`" in section
        assert "cd …" in section


class TestNoDeadPlumbing:
    def test_a_job_no_longer_records_a_wait_nothing_reads(self):
        from ctx.code.jobs import Job

        assert "wait_ms" not in {f.name for f in dataclasses.fields(Job)}
