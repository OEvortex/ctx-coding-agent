"""The interactive runtime a host drives.

:class:`GenUI` owns one streamed program: the source buffer, its ``$state``,
focus and the actions it has queued. :meth:`GenUI.render` parses what has
arrived, paints it through the renderer and caches the rows; :meth:`feed`
takes chunks; :meth:`handle_key` / :meth:`handle_mouse` route input to the
focused widget and :meth:`drain_actions` hands the host what the page asked
for. The host owns the event loop -- this object only holds plain state, like
the rest of ``ctx.term``."""

from __future__ import annotations

import copy
import logging
from dataclasses import dataclass, field

from ctx.term import cache as _cache
from ctx.term import theme as _theme

from .analysis import _collect_refs, _vars_of
from .evaluator import _ActionStep, _EvalMemo, _Evaluator
from .parser import _parse_program, _Program, _TailLine
from .renderer import _Renderer
from .values import _arg, _is_comp, _kids_of, _num, _str, _truthy, _unwrap
from .widgets import _Ctx, _Focusable

logger = logging.getLogger(__name__)


def parse_mouse_event(event: str) -> tuple[str, int, int] | None:
    """``mouse:wheelup:10:5`` -> ``("wheelup", row, col)``, 0-based.

    The inverse of ``ctx.term.keys`` mouse reports (1-based x/y on the
    wire). Returns ``None`` for anything that is not a mouse event.
    """
    parts = event.split(":")
    if len(parts) != 4 or parts[0] != "mouse":
        return None
    try:
        col, row = int(parts[2]) - 1, int(parts[3]) - 1
    except ValueError:
        return None
    return parts[1], row, col


@dataclass
class GenUI:
    """One streamed program: source buffer, ``$state``, focus and actions.

    Feed it chunks with :meth:`feed` while the model streams, paint it with
    :meth:`render` (``streaming=True`` until the stream ends), then -- if the
    host wants the answer to stay interactive -- route keys to
    :meth:`handle_key` and drain :meth:`drain_actions` after each key. The
    host owns the event loop; this object only holds plain state, like the
    rest of ``ctx.term``.
    """

    source: str = ""
    state: dict = field(default_factory=dict)
    focus_index: int = 0
    _hover_index: int = field(default=-1, repr=False)
    _mouse_down: bool = field(default=False, repr=False)
    _defaults: dict = field(default_factory=dict, repr=False)
    _program: _Program | None = field(default=None, repr=False)
    _parsed_source: str = field(default="", repr=False)
    _line_cache: dict[str, tuple] = field(default_factory=dict, repr=False)
    _tail: _TailLine = field(default_factory=_TailLine, repr=False)
    _tree_sig: tuple | None = field(default=None, repr=False)
    #: The nodes whose ids make up ``_tree_sig``, held so those ids stay taken
    #: and a fresh node cannot land on one of them.
    _tree_nodes: tuple = field(default=(), repr=False)
    _tree_version: int = field(default=0, repr=False)
    _memo: _EvalMemo = field(default_factory=_EvalMemo, repr=False)
    _focusables: list = field(default_factory=list, repr=False)
    _pending: list = field(default_factory=list, repr=False)
    _last_width: int = field(default=80, repr=False)
    _render_key: tuple | None = field(default=None, repr=False)
    _render_cache: list[str] = field(default_factory=list, repr=False)
    _focus_cache: list = field(default_factory=list, repr=False)

    # -- source --------------------------------------------------------------

    def set_source(self, source: str) -> None:
        """Replace the program (a finished answer, a replay, a new turn)."""
        self.source = source
        self.state = {}
        self._defaults = {}
        self.focus_index = 0
        self._parsed_source = ""
        self._program = None
        self._line_cache.clear()
        self._tail = _TailLine()
        self._tree_sig = None
        self._tree_nodes = ()
        self._tree_version += 1
        self._memo = _EvalMemo()

    def feed(self, chunk: str) -> None:
        """Append a streamed chunk; already-declared ``$defaults`` are kept."""
        self.source += chunk

    @property
    def errors(self) -> list[str]:
        self._ensure_parsed()
        return list(self._program.errors) if self._program else []

    @property
    def is_complete(self) -> bool:
        """True once ``root`` parses cleanly and every reference resolves."""
        self._ensure_parsed()
        if not self._program or self._program.errors or "root" not in self._program.defs:
            return False
        defined = {k for k in self._program.defs if not k.startswith("$")}
        return _collect_refs(self._program.defs["root"], self._program.defs) <= defined

    @property
    def pending_actions(self) -> list[dict]:
        return list(self._pending)

    def drain_actions(self) -> list[dict]:
        """``@ToAssistant`` / ``@CopyToClipboard`` / ``@OpenUrl`` results, in order.

        Each item is ``{"kind": "assistant"|"copy"|"open_url", "text": str,
        "context": object}``. ``copy`` is also applied to the terminal
        clipboard immediately; the host acts on the rest (send a turn, open
        a browser) because only it knows how.
        """
        drained, self._pending = self._pending, []
        return drained

    def _ensure_parsed(self) -> None:
        if self._parsed_source == self.source and self._program is not None:
            return
        program = _parse_program(self.source, self._line_cache, self._tail)
        # A stream chunk that only grows an unfinished line (or adds a comment)
        # leaves the definition tree identical; ``_tree_version`` only bumps
        # when the parsed nodes actually change so ``render`` can reuse its
        # previous rows instead of re-evaluating and repainting the whole page.
        sig = (tuple(program.order), tuple(id(program.defs[k]) for k in program.order))
        changed = sig != self._tree_sig
        self._program = program
        self._parsed_source = self.source
        self._tree_sig = sig
        self._tree_nodes = tuple(program.defs[k] for k in program.order)
        if changed:
            self._tree_version += 1
            self._init_state()

    def _init_state(self) -> None:
        assert self._program is not None
        evaluator = _Evaluator(self._program, self.state, self._memo)
        for key, node in self._program.defs.items():
            if not key.startswith("$"):
                continue
            name = key[1:]
            if name in self._defaults:
                continue
            value = evaluator.eval(node, {}, {})
            self._defaults[name] = copy.deepcopy(value)
            if name not in self.state:
                self.state[name] = copy.deepcopy(value)
        # A $variable the model reads but never declares starts as null.
        for node in self._program.defs.values():
            for var in _vars_of(node):
                self.state.setdefault(var, None)
                self._defaults.setdefault(var, None)

    def reset_state(self) -> None:
        for name, default in self._defaults.items():
            self.state[name] = copy.deepcopy(default)

    # -- painting --------------------------------------------------------------

    def render(
        self, width: int, *, streaming: bool = False, interactive: bool = False
    ) -> list[str]:
        width = max(1, int(width))
        self._last_width = width
        self._ensure_parsed()
        assert self._program is not None
        if "root" not in self._program.defs:
            return []
        cache_key = (
            self._tree_version,
            tuple(sorted((k, type(v), v) for k, v in self.state.items())),
            width,
            streaming,
            interactive,
            self.focus_index,
            self._hover_index,
            _theme.current().name,
            _cache.generation(),
        )
        if cache_key == self._render_key:
            self._focusables = list(self._focus_cache)
            return list(self._render_cache)
        evaluator = _Evaluator(self._program, self.state, self._memo)
        root_value = evaluator.eval(("ref", "root"), {}, {})
        ctx = _Ctx(
            width=width,
            interactive=interactive,
            focus_index=self.focus_index,
            hover_index=self._hover_index,
        )
        renderer = _Renderer(ctx)
        rows = renderer.render(root_value, width)
        self._focusables = ctx.focusables
        if self.focus_index >= len(self._focusables):
            self.focus_index = max(0, len(self._focusables) - 1)
        if self._hover_index >= len(self._focusables):
            self._hover_index = -1
        # Undefined references mid-stream are expected (definitions arrive
        # later), so evaluator/renderer errors are not surfaced here; parse
        # errors in ``self.errors`` are the host's completion signal.
        _ = streaming, ctx.errors, evaluator.errors
        end = len(rows)
        while end and not rows[end - 1]:
            end -= 1
        rows = rows[:end]
        self._render_key = cache_key
        self._render_cache = list(rows)
        self._focus_cache = list(ctx.focusables)
        return rows

    @property
    def focusables(self) -> list:
        """The focusable widgets from the most recent :meth:`render`."""
        return list(self._focusables)

    # -- actions ---------------------------------------------------------------

    def _execute(self, action: object) -> None:
        if action is None:
            return
        if isinstance(action, _ActionStep):
            self._execute_step(action)
            return
        if _is_comp(action, "Action"):
            steps = _kids_of(_arg(action[2], 0) if action[2] else [])
            for step in steps:
                self._execute(step)
            return
        if isinstance(action, list):
            for step in action:
                self._execute(step)

    def _execute_step(self, step: _ActionStep) -> None:
        self._ensure_parsed()
        assert self._program is not None
        evaluator = _Evaluator(self._program, self.state, self._memo)
        local = dict(step.locals_snapshot)
        cache: dict = {}
        args = step.args
        if step.name == "Set":
            if args and args[0][0] == "var" and len(args) > 1:
                self.state[args[0][1]] = evaluator.eval(args[1], local, cache)
        elif step.name == "Reset":
            for arg in args:
                if arg[0] == "var":
                    self.state[arg[1]] = copy.deepcopy(self._defaults.get(arg[1]))
        elif step.name == "ToAssistant":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            context = evaluator.eval(args[1], local, cache) if len(args) > 1 else None
            self._pending.append({"kind": "assistant", "text": text, "context": _unwrap(context)})
        elif step.name == "CopyToClipboard":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            self._pending.append({"kind": "copy", "text": text, "context": None})
            try:
                from ctx.term import clipboard

                clipboard.copy_text(text)
            except Exception:  # noqa: BLE001
                logger.debug("clipboard copy failed", exc_info=True)
        elif step.name == "OpenUrl":
            url = _str(evaluator.eval(args[0], local, cache)) if args else ""
            if url.startswith(("http://", "https://")):
                self._pending.append({"kind": "open_url", "text": url, "context": None})

    def activate(self) -> bool:
        """Run the focused widget's action; True when it was consumed."""
        if not self._focusables:
            self.render(self._last_width, interactive=True)
        if not self._focusables:
            return False
        self.focus_index = max(0, min(self.focus_index, len(self._focusables) - 1))
        item = self._focusables[self.focus_index]
        if item.disabled:
            return True
        if item.kind in ("button", "pressable"):
            self._execute(item.action)
            return True
        if item.kind == "checkbox" and item.binding:
            self.state[item.binding] = not _truthy(self.state.get(item.binding))
            return True
        return True

    # -- keys --------------------------------------------------------------------

    def handle_key(self, key: str) -> bool:
        """Route one ``ctx.term.keys`` event; True when the widget consumed it."""
        if not self._focusables:
            self.render(self._last_width, interactive=True)
        if not self._focusables:
            return False
        count = len(self._focusables)
        self.focus_index = max(0, min(self.focus_index, count - 1))
        item = self._focusables[self.focus_index]

        def cycle(delta: int) -> bool:
            self.focus_index = (self.focus_index + delta) % count
            return True

        if key in ("tab", "ctrl+n"):
            return cycle(1)
        if key == "shift+tab" or key == "ctrl+p":
            return cycle(-1)
        if item.kind in ("button", "pressable", "checkbox") and key in ("down", "right"):
            if item.kind == "checkbox" and key == "right":
                pass  # fall through to activation kinds below
            else:
                return cycle(1)
        if (
            item.kind in ("button", "pressable", "checkbox")
            and key in ("up", "left")
            and item.kind != "checkbox"
        ):
            return cycle(-1)

        if item.kind == "slider" and item.binding:
            if key not in ("left", "right", "up", "down"):
                return False
            current = _num(self.state.get(item.binding)) or 0.0
            step = item.step or _default_step(item)
            delta = step if key in ("right", "up") else -step
            value = current + delta
            if item.minimum is not None:
                value = max(item.minimum, value)
            if item.maximum is not None:
                value = min(item.maximum, value)
            self.state[item.binding] = _tidy_number(value)
            return True

        if item.kind in ("select", "segmented", "radiogroup") and item.binding:
            if key not in ("left", "right", "up", "down"):
                return False
            if not item.options:
                return True
            current = self.state.get(item.binding)
            index = next((i for i, (v, _t, _d) in enumerate(item.options) if v == current), 0)
            delta = 1 if key in ("right", "down") else -1
            self.state[item.binding] = item.options[(index + delta) % len(item.options)][0]
            return True

        if item.kind in ("input", "textarea"):
            if key == "backspace":
                if item.binding:
                    text = _str(self.state.get(item.binding))
                    self._set_input(item, text[:-1])
                return True
            if key in ("enter", "down"):
                return cycle(1)
            if key == "up":
                return cycle(-1)
            if len(key) == 1:
                if item.input_type == "number" and key not in "0123456789.-":
                    return True
                if item.binding:
                    self._set_input(item, _str(self.state.get(item.binding)) + key)
                return True
            return False

        if key in ("enter", " "):
            return self.activate()
        return False

    # -- mouse -----------------------------------------------------------------

    def _widget_at(self, row: int, col: int) -> int | None:
        """The innermost widget under a cell: last registered wins."""
        for index in range(len(self._focusables) - 1, -1, -1):
            item = self._focusables[index]
            if not (item.rect_row <= row < item.rect_row + item.rect_height):
                continue
            if item.rect_width <= 0 or item.rect_col <= col < item.rect_col + item.rect_width:
                return index
        return None

    def _set_slider_col(self, item: _Focusable, col: int) -> bool:
        if item.binding is None or item.track is None:
            return False
        current = _num(self.state.get(item.binding)) or 0.0
        low = item.minimum if item.minimum is not None else 0.0
        high = item.maximum if item.maximum is not None else max(low + 1, current)
        start, track_width = item.track
        ratio = 0.0 if track_width <= 1 else (col - start) / (track_width - 1)
        ratio = max(0.0, min(1.0, ratio))
        value = low + ratio * (high - low)
        step = item.step or _default_step(item)
        if step:
            value = low + round((value - low) / step) * step
        new_value = _tidy_number(max(low, min(high, value)))
        changed = new_value != self.state.get(item.binding)
        self.state[item.binding] = new_value
        return changed

    def _cycle_choice(self, item: _Focusable, delta: int) -> bool:
        if item.binding is None or not item.options:
            return False
        current = self.state.get(item.binding)
        index = next(
            (i for i, (value, _text, _desc) in enumerate(item.options) if value == current), 0
        )
        self.state[item.binding] = item.options[(index + delta) % len(item.options)][0]
        return True

    def _step_slider(self, item: _Focusable, delta: int) -> bool:
        if item.binding is None:
            return False
        current = _num(self.state.get(item.binding)) or 0.0
        value = current + delta * (item.step or _default_step(item))
        if item.minimum is not None:
            value = max(item.minimum, value)
        if item.maximum is not None:
            value = min(item.maximum, value)
        new_value = _tidy_number(value)
        changed = new_value != self.state.get(item.binding)
        self.state[item.binding] = new_value
        return changed

    def handle_mouse(self, action: str, row: int, col: int) -> bool:
        """Route one mouse report (0-based row/col in the rendered frame).

        ``action`` is a ``ctx.term.keys`` mouse verb: ``left``/``middle``/
        ``right`` (press), ``release``, ``move``, ``wheelup``/``wheeldown``
        -- see :func:`parse_mouse_event`. Pressing a widget focuses it and
        applies it: sliders take their value from the column (and drag via
        ``move`` while held), segmented/radio/select pick the clicked
        option, buttons and checkboxes activate. Wheel over a widget steps
        it. Returns whether the widget consumed the event.
        """
        if not self._focusables:
            self.render(self._last_width, interactive=True)
        if not self._focusables:
            return False
        index = self._widget_at(row, col)
        if action == "move":
            if self._mouse_down and 0 <= self.focus_index < len(self._focusables):
                focused = self._focusables[self.focus_index]
                if focused.kind == "slider":
                    # Dragging follows the column even off the track row.
                    return self._set_slider_col(focused, col)
            hover = index if index is not None else -1
            changed = hover != self._hover_index
            self._hover_index = hover
            return changed
        if action == "release":
            self._mouse_down = False
            return False
        if action in ("wheelup", "wheeldown"):
            if index is None:
                return False
            item = self._focusables[index]
            delta = 1 if action == "wheelup" else -1
            self.focus_index = index
            self._hover_index = index
            if item.kind == "slider":
                return self._step_slider(item, delta)
            if item.kind in ("select", "segmented", "radiogroup"):
                return self._cycle_choice(item, delta)
            return False
        if action != "left":
            if index is not None:
                self._hover_index = index
            return False
        if index is None:
            self._hover_index = -1
            self._mouse_down = False
            return False
        self._hover_index = index
        self.focus_index = index
        self._mouse_down = True
        item = self._focusables[index]
        if item.disabled:
            return True
        if item.kind == "slider":
            return self._set_slider_col(item, col)
        if item.segments and row == item.segment_row:
            for start, end, value in item.segments:
                if start <= col < end and item.binding is not None:
                    self.state[item.binding] = value
                    return True
            return True
        if item.segments and item.kind != "select":
            return True  # segmented/pills: clicked the widget, missed a segment
        if item.kind == "radiogroup" and item.option_rows:
            for row_start, row_end, value in item.option_rows:
                if row_start <= row < row_end and item.binding is not None:
                    self.state[item.binding] = value
                    return True
            return True
        if item.kind == "select":
            return self._cycle_choice(item, 1)
        if item.kind in ("button", "pressable", "checkbox"):
            return self.activate()
        return True  # input/textarea: the click only focuses

    def _set_input(self, item: _Focusable, text: str) -> None:
        if item.binding is None:
            return
        if item.input_type != "number":
            self.state[item.binding] = text
            return
        if text in ("", "-", "."):
            self.state[item.binding] = None if text == "" else text
            return
        try:
            self.state[item.binding] = int(text)
        except ValueError:
            try:
                self.state[item.binding] = float(text)
            except ValueError:
                self.state[item.binding] = text

    def reset_focus(self) -> None:
        self.focus_index = 0


def render(source: str, cols: int, *, streaming: bool = False) -> list[str]:
    """Render one program to rows with no interaction (tests, previews)."""
    ui = GenUI(source)
    return ui.render(cols, streaming=streaming)


def _default_step(item: _Focusable) -> float:
    if item.minimum is not None and item.maximum is not None and item.maximum > item.minimum:
        span = item.maximum - item.minimum
        for candidate in (100, 50, 20, 10, 5, 2, 1, 0.5, 0.1):
            if span / candidate >= 5:
                return candidate if span / candidate < 200 else 1.0
        return 1.0
    return 1.0


def _tidy_number(value: float) -> object:
    return int(value) if float(value).is_integer() else round(value, 6)
