"""Interactive demo for the retained widget runtime and core widgets.

    uv run python packages/term/examples/widget_demo.py
    uv run python packages/term/examples/widget_demo.py --capture
    uv run python packages/term/examples/widget_demo.py --cols 100 --rows 30

Keys: ``Tab``/``Shift+Tab`` move focus, type to edit the field, ``Space`` toggles
the checkbox, ``←``/``→`` adjust the slider and select, ``Enter`` activates a
button or opens the select, ``Ctrl+C`` quits.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from ctx.term import ansi
from ctx.term.app import App, Screen
from ctx.term.events import Message
from ctx.term.widgets import (
    Button,
    Checkbox,
    Footer,
    Input,
    Label,
    ProgressBar,
    Select,
    Slider,
    Vertical,
)


class DemoScreen(Screen):
    def compose(self):
        self.field = Input("Ada", id="name")
        self.notify = Checkbox("Notifications", value=True, id="notify")
        self.volume = Slider(50, label="Volume", id="volume")
        self.theme = Select([("Dark", "dark"), ("Light", "light")], active=0, id="theme")
        self.run = Button("Run", id="run")
        self.progress = ProgressBar(0.42, id="progress")
        self.status = Label("Ready", id="status")
        self.footer = Footer(
            [
                "Tab focus",
                "type to edit",
                "Space toggle",
                "←/→ adjust",
                "Enter select",
                "Ctrl+C quit",
            ]
        )
        self.root = Vertical(
            self.field,
            self.notify,
            self.volume,
            self.theme,
            self.run,
            self.progress,
            self.status,
            self.footer,
            id="root",
        )
        return [self.root]

    def on_mount(self) -> None:
        self.field.focus()

    def render(self, cols: int, rows: int) -> list[str]:
        return self.root.render(cols, rows)

    def on_pressed(self, message: Message) -> None:
        if message.control is self.run:
            self.status.text = f"Running · volume {self.volume.value:g}"

    def on_changed(self, message: Message) -> None:
        if message.control is not self.run:
            self.status.text = f"Changed · {type(message.control).__name__}"


class DemoApp(App):
    TITLE = "ctx.term widgets"
    CSS = "#root { padding: 1 2; } #theme { height: 2; }"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="widget-demo", description="Interactive demo for the retained widget runtime."
    )
    parser.add_argument(
        "--capture",
        action="store_true",
        help="print the rendered screen as plain text and exit (no tty needed)",
    )
    parser.add_argument("--cols", type=int, default=80, help="capture width (default 80)")
    parser.add_argument("--rows", type=int, default=24, help="capture height (default 24)")
    args = parser.parse_args(argv)
    app = DemoApp(DemoScreen())
    if (
        args.capture
        or os.environ.get("TERM") == "dumb"
        or not (sys.stdin.isatty() and sys.stdout.isatty())
    ):
        rows = app.screen.render_styled(max(24, args.cols), max(8, args.rows))
        print("\n".join(ansi.strip_ansi(row) for row in rows))
        return 0
    return app.run()


if __name__ == "__main__":
    raise SystemExit(main())
