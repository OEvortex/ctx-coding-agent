"""Data and rich widgets: tables, trees, logs, markdown, diffs, and palettes."""

from pathlib import Path

from ctx.term import ansi
from ctx.term.app import App, Screen
from ctx.term.events import Key, Message
from ctx.term.widgets import (
    CommandPalette,
    DataTable,
    Diff,
    DirectoryTree,
    Footer,
    Header,
    Log,
    Markdown,
    MarkdownViewer,
    RichLog,
    Toast,
    Tooltip,
    Tree,
)


class Host(Screen):
    def __init__(self, widget):
        super().__init__()
        self.widget = widget
        self.received: list[tuple[str, object]] = []

    def compose(self):
        return [self.widget]

    def on_option_selected(self, message: Message) -> None:
        self.received.append(("selected", message.control))


def _mount(widget):
    host = Host(widget)
    app = App(host)
    return app, host


def test_data_table_renders_headers_and_navigates():
    table = DataTable([["1", "alpha"], ["2", "beta"]], headers=["id", "name"])
    app, _host = _mount(table)
    app.focus(table)
    rendered = "\n".join(ansi.strip_ansi(row) for row in table.render(30, 4))
    assert "id" in rendered and "alpha" in rendered and "beta" in rendered
    assert "›" in rendered
    app.handle_key("down")
    assert table.selected == 1
    moved = "\n".join(ansi.strip_ansi(row) for row in table.render(30, 4))
    beta_row = next(row for row in moved.splitlines() if "beta" in row)
    assert "›" in beta_row
    app.handle_key("home")
    assert table.selected == 0


def test_tree_and_directory_tree():
    tree = Tree([("root", [("child", [])])])
    app, _host = _mount(tree)
    app.focus(tree)
    rows = "\n".join(ansi.strip_ansi(row) for row in tree.render(30, 3))
    assert "root" in rows
    app.handle_key("down")
    assert tree.cursor >= 0
    app.handle_key("enter")

    collapsed = Tree([("root", [("child", [])])])
    collapsed.tree.toggle(0)
    collapsed.on_key(Key("down"))
    assert collapsed.cursor == 0

    directory = DirectoryTree(".", max_depth=1)
    assert "root" in type(directory).__name__.lower() or directory.tree is not None


def test_rich_log_streams_and_scrolls():
    log = RichLog(rows=2)
    app, _host = _mount(log)
    app.focus(log)
    log.append("one\ntwo\nthree\nfour\n")
    rows = log.render(20, 2)
    assert any("three" in row or "four" in row for row in rows)
    app.handle_key("up")
    assert not log.log.at_bottom
    app.handle_key("end")
    assert log.log.at_bottom

    plain = Log(rows=2)
    plain.append("alpha\nbeta\n")
    assert any("beta" in row for row in plain.render(20, 2))


def test_markdown_viewer_scrolls():
    text = "\n".join(f"line {i}" for i in range(20))
    markdown = Markdown("# Title\n\nbody")
    assert any("Title" in ansi.strip_ansi(row) for row in markdown.render(30, 4))

    viewer = MarkdownViewer(text)
    app, _host = _mount(viewer)
    app.focus(viewer)
    first = viewer.render(20, 3)
    assert "line 0" in first[0]
    app.handle_key("pagedown")
    later = viewer.render(20, 3)
    assert later != first


def test_diff_widget_renders_changes():
    widget = Diff("old\n", "new\n", path="file.txt", style="unified")
    rows = [ansi.strip_ansi(row) for row in widget.render(40, 4)]
    joined = "\n".join(rows)
    assert "old" in joined and "new" in joined


def test_header_footer_toast_and_tooltip():
    header = Header("My App", subtitle="ready").render(30, 2)
    assert "My App" in ansi.strip_ansi(header[0])
    assert "ready" in ansi.strip_ansi(header[0])

    footer = Footer(["q quit", "tab next"]).render(40, 1)
    assert "q quit" in ansi.strip_ansi(footer[0])

    toast = Toast("Saved", title="Notice").render(30, 3)
    assert any("Saved" in ansi.strip_ansi(row) for row in toast)
    tooltip = Tooltip("More info").render(30, 1)
    assert "More info" in ansi.strip_ansi(tooltip[0])


def test_command_palette_filters_and_runs_commands():
    called: list[str] = []
    palette = CommandPalette(
        [
            ("Open file", lambda: called.append("open")),
            ("Close window", lambda: called.append("close")),
        ]
    )
    app, host = _mount(palette)
    app.focus(palette)
    app.handle_key("c")
    app.handle_key("l")
    rows = [ansi.strip_ansi(row) for row in palette.render(40, 4)]
    assert any("Close window" in row for row in rows)
    assert not any("Open file" in row for row in rows)
    app.handle_key("enter")
    app.pump()
    assert called == ["close"]
    assert host.received[-1] == ("selected", palette)


def test_missing_directory_is_empty(tmp_path: Path):
    missing = tmp_path / "does-not-exist"
    tree = DirectoryTree(missing)
    assert tree.tree is not None
    assert tree.render(30, 2)


def test_rich_log_viewport_follows_the_rendered_height():
    log = RichLog(rows=10)
    for index in range(20):
        log.append(f"line {index}\n")
    rows = [ansi.strip_ansi(row).rstrip() for row in log.render(20, 4)]
    assert rows[-1] == "line 19"
    assert "earlier lines" in rows[0]


def test_rich_log_page_scroll_moves_one_page():
    log = RichLog(rows=10)
    for index in range(30):
        log.append(f"line {index}\n")
    app, _host = _mount(log)
    app.focus(log)
    log.render(20, 5)
    app.handle_key("pageup")
    rows = [ansi.strip_ansi(row).rstrip() for row in log.render(20, 5)]
    assert "line 22" in rows[1]
    assert "line 25" in rows[-1]
    assert not any("line 0" in row for row in rows)


def test_tree_scrolls_its_viewport_with_the_cursor():
    tree = Tree([(f"node {index}", []) for index in range(10)])
    app, _host = _mount(tree)
    app.focus(tree)
    for _ in range(7):
        app.handle_key("down")
    rendered = "\n".join(ansi.strip_ansi(row) for row in tree.render(20, 3))
    assert "node 7" in rendered
    assert "node 0" not in rendered
    app.handle_key("home")
    rendered = "\n".join(ansi.strip_ansi(row) for row in tree.render(20, 3))
    assert "node 0" in rendered


def test_data_table_keeps_the_selection_visible_when_rows_wrap():
    rows = [[f"row{index}", f"long description number {index}"] for index in range(8)]
    table = DataTable(rows, headers=["id", "desc"])
    app, _host = _mount(table)
    app.focus(table)
    app.handle_key("end")
    rendered = [ansi.strip_ansi(row) for row in table.render(20, 6)]
    assert any("number 7" in row for row in rendered)
    assert "id" in rendered[0]
    assert all(ansi.width(row) <= 20 for row in rendered)


def test_command_palette_scrolls_the_selection_into_view():
    palette = CommandPalette([(f"cmd-{index:02d}", lambda: None) for index in range(10)])
    app, _host = _mount(palette)
    app.focus(palette)
    for _ in range(7):
        app.handle_key("down")
    rendered = "\n".join(ansi.strip_ansi(row) for row in palette.render(30, 4))
    assert "cmd-07" in rendered
    assert "cmd-00" not in rendered


def test_tree_toggles_with_the_decoded_space_key():
    tree = Tree([("root", [("child", [])])])
    app, _host = _mount(tree)
    app.focus(tree)
    assert tree.tree.is_expanded(0)
    app.handle_key(" ")
    assert not tree.tree.is_expanded(0)
