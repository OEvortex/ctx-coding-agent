"""The docs index stays honest: every page reachable, every link lands.

A page nobody links to is a page nobody reads, and a link to a heading that
moved is a dead end. These checks read the files as text -- no build step, no
network -- and name the page and the exact target that failed.
"""

import re
from pathlib import Path

_TERM = Path(__file__).resolve().parents[1]
DOCS = _TERM / "docs"
PACKAGE = _TERM / "src" / "ctx" / "term"

_LINK = re.compile(r"\[[^\]]*\]\(([^)\s]+)\)")
_HEADING = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*$", re.M)
_FENCE = re.compile(r"^```.*?^```", re.M | re.S)
_CODE_SPAN = re.compile(r"``[^\n]*?``|`[^`\n]*`")
_MODULE_ROW = re.compile(r"^\| `ctx\.term(?:\.([\w.]+))?` \|", re.M)
_README_ROW = re.compile(r"^\| \[`(\w+)`\]\(src/ctx/term/", re.M)
_SKIP = ("http://", "https://", "mailto:", "drive://")


def _slug(heading: str) -> str:
    """GitHub's heading anchor: lower-case, punctuation out, spaces to '-'."""
    text = re.sub(r"[^\w \t-]", "", heading.lower())
    return re.sub(r"[ \t]+", lambda run: "-" * len(run.group()), text)


def _pages() -> list[Path]:
    return sorted(DOCS.glob("*.md"))


def _prose(text: str) -> str:
    """The page without its code: a link in a fence or a code span is sample."""
    return _CODE_SPAN.sub("", _FENCE.sub("", text))


def _links(text: str):
    for match in _LINK.finditer(_prose(text)):
        target = match.group(1)
        if not target.startswith(_SKIP):
            yield target


def _slugs(text: str) -> set[str]:
    return {_slug(heading) for heading in _HEADING.findall(text)}


def test_every_page_is_linked_from_the_index():
    linked = {target.split("#")[0] for target in _links((DOCS / "README.md").read_text())}
    orphans = [
        page.name for page in _pages() if page.name != "README.md" and page.name not in linked
    ]
    assert orphans == [], f"docs/README.md does not link: {orphans}"


def test_every_link_resolves():
    # The package README counts too: it is where a person lands first.
    scanned = [(page, DOCS) for page in _pages()] + [(_TERM / "README.md", _TERM)]
    dead = []
    for page, base in scanned:
        for target in _links(page.read_text()):
            path, _, anchor = target.partition("#")
            dest = (base / path) if path else page
            where = f"{page.relative_to(_TERM)}: {target!r}"
            if not dest.is_file():
                dead.append(f"{where} -> no such file")
            elif anchor and anchor not in _slugs(dest.read_text()):
                dead.append(f"{where} -> {dest.name} has no heading #{anchor}")
    assert dead == [], "dead links:\n" + "\n".join(dead)


def _modules() -> list[str]:
    rows = _MODULE_ROW.finditer((DOCS / "api-reference.md").read_text())
    return sorted({match.group(1) or "" for match in rows})


def _real_modules() -> set[str]:
    files = {path.stem for path in PACKAGE.glob("*.py") if path.name != "__init__.py"}
    return files | {path.name for path in PACKAGE.iterdir() if (path / "__init__.py").is_file()}


def test_api_reference_lists_modules_that_exist():
    missing = [
        name
        for name in _modules()
        if not (PACKAGE / f"{name}.py").is_file()
        and not (PACKAGE / name / "__init__.py").is_file()
    ]
    assert missing == [], f"api-reference.md documents modules that do not exist: {missing}"


def test_api_reference_lists_every_module():
    unlisted = sorted(_real_modules() - set(_modules()))
    assert unlisted == [], f"api-reference.md has no row for: {unlisted}"


def test_package_readme_lists_every_module():
    import ctx.term as term

    rows = set(_README_ROW.findall((_TERM / "README.md").read_text()))
    exported = set(term.__all__)
    assert sorted(exported - rows) == [], (
        f"packages/term/README.md misses: {sorted(exported - rows)}"
    )
    assert sorted(rows - exported) == [], (
        f"packages/term/README.md names non-modules: {sorted(rows - exported)}"
    )
