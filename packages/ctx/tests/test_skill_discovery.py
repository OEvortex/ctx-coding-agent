"""Skill discovery: what gets loaded, what gets warned about, what is dropped."""

from __future__ import annotations

from ctx.agent.context.skills import _load_skill_from_dir


def _write_skill(root, name, body, frontmatter=""):
    skill_dir = root / "skills" / name
    skill_dir.mkdir(parents=True)
    text = f"---\nname: {name}\n{frontmatter}---\n{body}"
    (skill_dir / "SKILL.md").write_text(text, encoding="utf-8")
    return skill_dir


def test_a_described_skill_loads_without_warnings(tmp_path):
    skill_dir = _write_skill(
        tmp_path, "demo", "# Demo\n\nDo the thing.\n", "description: a demo\n"
    )
    skill, warnings = _load_skill_from_dir(skill_dir)
    assert skill is not None
    assert skill.description == "a demo"
    assert warnings == []


def test_a_skill_without_a_description_still_loads(tmp_path):
    # Dropping it hid the skill from the catalog, /skills and the skill tool, so
    # an author who mistyped the frontmatter saw nothing happen and no reason.
    skill_dir = _write_skill(tmp_path, "undocumented", "# Undocumented skill\n\nSteps here.\n")
    skill, warnings = _load_skill_from_dir(skill_dir)
    assert skill is not None
    assert skill.description == "Undocumented skill"
    assert any("no description" in warning.message for warning in warnings)


def test_an_empty_skill_still_loads_under_its_name(tmp_path):
    skill_dir = _write_skill(tmp_path, "bare", "\n\n")
    skill, warnings = _load_skill_from_dir(skill_dir)
    assert skill is not None
    assert skill.description == "bare"
    assert warnings


def test_a_directory_without_skill_md_is_not_a_skill(tmp_path):
    empty = tmp_path / "skills" / "notaskill"
    empty.mkdir(parents=True)
    skill, warnings = _load_skill_from_dir(empty)
    assert skill is None
    assert warnings == []


class TestDiscoveryCache:
    def test_a_rewritten_skill_is_read_again(self, tmp_path, monkeypatch):
        from ctx.agent.context import skills as skills_mod

        monkeypatch.setattr(skills_mod, "_project_skill_dirs", lambda cwd: [tmp_path / "skills"])
        monkeypatch.setattr(skills_mod, "get_user_skills_dir", lambda: tmp_path / "no-user")
        monkeypatch.setattr(skills_mod, "get_ctx_config_dir", lambda: tmp_path / "no-ctx")

        skill_dir = _write_skill(tmp_path, "demo", "one", "description: first\n")
        first = skills_mod.load_skills(str(tmp_path))
        assert [s.description for s in first.skills] == ["first"]

        (skill_dir / "SKILL.md").write_text("---\nname: demo\ndescription: second\n---\ntwo\n")
        second = skills_mod.load_skills(str(tmp_path))
        assert [s.description for s in second.skills] == ["second"]

    def test_a_new_skill_directory_is_picked_up(self, tmp_path, monkeypatch):
        from ctx.agent.context import skills as skills_mod

        monkeypatch.setattr(skills_mod, "_project_skill_dirs", lambda cwd: [tmp_path / "skills"])
        monkeypatch.setattr(skills_mod, "get_user_skills_dir", lambda: tmp_path / "no-user")
        monkeypatch.setattr(skills_mod, "get_ctx_config_dir", lambda: tmp_path / "no-ctx")

        _write_skill(tmp_path, "one", "body", "description: one\n")
        assert [s.name for s in skills_mod.load_skills(str(tmp_path)).skills] == ["one"]

        _write_skill(tmp_path, "two", "body", "description: two\n")
        assert sorted(s.name for s in skills_mod.load_skills(str(tmp_path)).skills) == [
            "one",
            "two",
        ]
