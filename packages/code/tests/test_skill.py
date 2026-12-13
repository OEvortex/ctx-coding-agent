"""Skill tool: lookup, listing, file reads and the <skill_content> envelope."""

import re

import pytest
from ctx.agent.context.skills import Skill
from ctx.code.tools import skill as skill_mod
from ctx.code.tools.skill import SkillParams, SkillTool, find_skill
from ctx.protocol.types import ToolResult


@pytest.fixture
def skill_dir(tmp_path, monkeypatch):
    d = tmp_path / "skills" / "demo"
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text("---\nname: demo\ndescription: test skill\n---\nDo the thing.\n")
    (d / "helper.py").write_text("# helper\n")
    project = [Skill(path=str(d / "SKILL.md"), name="demo", description="test skill")]
    monkeypatch.setattr(
        skill_mod, "load_skills", lambda cwd=None: type("R", (), {"skills": project})()
    )
    monkeypatch.setattr(
        skill_mod, "load_builtin_cmd_skills", lambda *a, **k: type("R", (), {"skills": []})()
    )
    monkeypatch.chdir(tmp_path)
    return d


class TestFindSkill:
    def test_finds_by_name(self, skill_dir):
        skill = find_skill("demo", ".")
        assert skill is not None
        assert skill.name == "demo"

    def test_unknown_returns_none(self, skill_dir):
        assert find_skill("nope", ".") is None


class TestSiblings:
    def test_lists_files_beside_skill_md(self, skill_dir):
        sibs = skill_mod._siblings(skill_dir / "SKILL.md")
        assert "helper.py" in sibs
        assert "SKILL.md" not in sibs


class TestExecute:
    @pytest.mark.asyncio
    async def test_loads_skill_body(self, skill_dir):
        result = await SkillTool().execute(SkillParams(name="demo"))
        assert isinstance(result, ToolResult)
        assert result.success
        text = result.result or ""
        assert "Do the thing." in text
        assert "<skill_content" in text
        assert "helper.py" in text

    @pytest.mark.asyncio
    async def test_missing_skill_fails(self, skill_dir):
        result = await SkillTool().execute(SkillParams(name="ghost"))
        assert not result.success
        assert "ghost" in (result.result or "")

    @pytest.mark.asyncio
    async def test_file_param_reads_sibling(self, skill_dir):
        result = await SkillTool().execute(SkillParams(name="demo", file="helper.py"))
        assert result.success
        assert "# helper" in (result.result or "")

    @pytest.mark.asyncio
    async def test_missing_file_fails(self, skill_dir):
        result = await SkillTool().execute(SkillParams(name="demo", file="nope.py"))
        assert not result.success


class TestTheCallShapesThePromptAdvertises:
    """The catalog text names calls; every one of them must validate."""

    @staticmethod
    def _advertised(prompt: str) -> list[dict[str, str]]:
        calls = []
        for raw in re.findall(r"skill\(([^)]*)\)", prompt):
            kwargs: dict[str, str] = {}
            for part in raw.split(","):
                key, _, value = part.partition("=")
                if key.strip():
                    kwargs[key.strip()] = value.strip().strip("\"'")
            calls.append(kwargs)
        return calls

    def test_the_catalog_only_names_fields_the_tool_has(self, skill_dir):
        from ctx.agent.context.skills import formatted_skills

        prompt = formatted_skills(
            [Skill(path=str(skill_dir / "SKILL.md"), name="demo", description="test skill")]
        )
        calls = self._advertised(prompt)
        assert calls, "the catalog should tell the model how to load a skill"
        for call in calls:
            SkillParams(**call)

    def test_the_index_overflow_points_at_a_real_action(self, skill_dir):
        from ctx.agent.context.skills import formatted_skills_index

        prompt = formatted_skills_index(
            [Skill(path=str(skill_dir / "SKILL.md"), name="demo", description="d")],
            budget_tokens=1,
        )
        for call in self._advertised(prompt):
            SkillParams(**call)


class TestListAction:
    @pytest.mark.asyncio
    async def test_list_names_every_skill_with_its_description(self, skill_dir):
        result = await SkillTool().execute(SkillParams(action="list"))
        assert result.success
        text = result.result or ""
        assert "demo" in text
        assert "test skill" in text

    @pytest.mark.asyncio
    async def test_list_needs_no_name(self, skill_dir):
        # `<available_skills>` is budgeted; a skill it omits must still be findable.
        assert SkillParams(action="list").name == ""
        result = await SkillTool().execute(SkillParams(action="list"))
        assert result.success


class TestNameMatching:
    @pytest.mark.parametrize("written", ["demo", "Demo", " demo ", "skills/demo", "demo/SKILL.md"])
    @pytest.mark.asyncio
    async def test_a_real_world_spelling_still_finds_the_skill(self, skill_dir, written):
        result = await SkillTool().execute(SkillParams(name=written))
        assert result.success, result.result
        assert 'name="demo"' in (result.result or "")

    @pytest.mark.asyncio
    async def test_an_unknown_name_says_what_can_be_loaded(self, skill_dir):
        result = await SkillTool().execute(SkillParams(name="demos"))
        assert not result.success
        text = result.result or ""
        assert "demo" in text
        assert "list" in text or "Loadable" in text

    @pytest.mark.asyncio
    async def test_a_missing_name_asks_for_one_instead_of_failing_validation(self, skill_dir):
        result = await SkillTool().execute(SkillParams())
        assert not result.success
        assert "list" in (result.result or "")


class TestFileStaysInsideTheSkill:
    @pytest.mark.asyncio
    async def test_a_parent_directory_file_is_refused(self, skill_dir):
        result = await SkillTool().execute(SkillParams(name="demo", file="../../secret.txt"))
        assert not result.success
        assert "outside" in (result.result or "")

    @pytest.mark.asyncio
    async def test_a_nested_file_is_still_allowed(self, skill_dir):
        (skill_dir / "scripts").mkdir()
        (skill_dir / "scripts" / "run.py").write_text("# run\n")
        result = await SkillTool().execute(SkillParams(name="demo", file="scripts/run.py"))
        assert result.success
        assert "# run" in (result.result or "")
