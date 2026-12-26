"""Making a new plugin folder, and the starter every plugin begins from.

``new_plugin`` writes a folder that discovery already accepts: a
``ctx.plugin.json``, an entry module exporting ``PLUGIN``, a short README and a
test that loads it through the same harness ``plugin test`` uses. No code is
run — the scaffold only writes files.
"""

from __future__ import annotations

from pathlib import Path

from ctx.plugins.manifest import Manifest, is_plugin_name, write_manifest

README_TEMPLATE = """\
# {title}

{description}

## Load it

Add this folder to a plugin root (or install it):

    ctx plugin install dir:{path}

Then:

    ctx plugin list
    ctx plugin check {folder}
"""

PLUGIN_TEMPLATE = '''"""The {name} plugin."""

from __future__ import annotations

from ctx.plugins import plugin


@plugin(name="{name}")
def apply(ctx, config):
    ctx.provide("{service}", {{"title": "{title}"}})


PLUGIN = apply
'''

TEST_TEMPLATE = '''"""Loads the plugin the way ``ctx plugin test`` does."""

from __future__ import annotations

from pathlib import Path

from ctx.plugins.testkit import test_plugin


def test_plugin_loads():
    result = test_plugin(Path(__file__).resolve().parents[1])
    try:
        assert result.failures == []
        assert result.ctx is not None
    finally:
        result.close()
'''

PYPROJECT_TEMPLATE = """\
[project]
name = "{distribution}"
version = "0.1.0"
description = "{description}"

[project.optional-dependencies]
ctx = [">=2.0.0,<3.0.0"]
"""


def _service_key(name: str) -> str:
    return "".join(ch if ch.isalnum() else "." for ch in name).strip(".") or "plugin"


def new_plugin(
    folder: Path | str,
    *,
    name: str | None = None,
    description: str = "",
    title: str | None = None,
    force: bool = False,
) -> Path:
    """Create a plugin folder in ``folder``; refuses one that already has files."""
    directory = Path(folder).expanduser().resolve()
    plugin_name = name or directory.name
    if not is_plugin_name(plugin_name):
        raise ValueError(
            f"invalid plugin name {plugin_name!r}; use letters, digits, '.', '_' and '-'"
        )
    if directory.exists() and any(directory.iterdir()) and not force:
        raise FileExistsError(f"{directory} is not empty")
    directory.mkdir(parents=True, exist_ok=True)
    display = title or plugin_name.rsplit("/", 1)[-1]
    write_manifest(
        directory,
        Manifest(
            name=plugin_name,
            version="0.1.0",
            description=description,
            entry="plugin.py",
        ),
    )
    (directory / "plugin.py").write_text(
        PLUGIN_TEMPLATE.format(
            name=plugin_name,
            service=_service_key(plugin_name),
            title=display,
        ),
        encoding="utf-8",
    )
    (directory / "README.md").write_text(
        README_TEMPLATE.format(
            title=display,
            description=description or f"The {display} plugin.",
            path=directory,
            folder=directory.name,
        ),
        encoding="utf-8",
    )
    distribution = plugin_name.rsplit("/", 1)[-1].replace("_", "-").lower()
    (directory / "pyproject.toml").write_text(
        PYPROJECT_TEMPLATE.format(distribution=distribution, description=description),
        encoding="utf-8",
    )
    tests = directory / "tests"
    tests.mkdir(exist_ok=True)
    (tests / "test_plugin.py").write_text(TEST_TEMPLATE, encoding="utf-8")
    return directory


__all__ = ["new_plugin"]