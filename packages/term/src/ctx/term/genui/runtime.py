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
import math
from dataclasses import dataclass, field

from ctx.term import ansi
from ctx.term import cache as _cache
from ctx.term import mouse as _mouse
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

    Delegates to :func:`ctx.term.mouse.parse_mouse`, so modifiers and click
    chains parse the same way here. A double/triple click reports its base
    press action; ``hover`` stays ``hover``. Returns ``None`` for anything
    that is not a mouse event.
    """
    parsed = _mouse.parse_mouse(event)
    if parsed is None:
        return None
    return parsed.action, parsed.row, parsed.col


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
    _cursors: dict = field(default_factory=dict, repr=False)
    _choice_indices: dict = field(default_factory=dict, repr=False)
    _buffers: dict = field(default_factory=dict, repr=False)
    _history: list = field(default_factory=list, repr=False)
    _drag_recorded: bool = field(default=False, repr=False)
    #: Per-source fetch status: ``"pending"`` while the host is answering, the
    #: error text after a failure, absent once a value has landed. Keyed by the
    #: source name a program passes to ``@Fetch`` / ``Query``.
    _fetches: dict = field(default_factory=dict, repr=False)
    #: Bindings that each in-flight source will write its value into.
    _fetch_targets: dict = field(default_factory=dict, repr=False)
    #: A short status message from the last action ("Copied to clipboard"),
    #: painted as the last row until the host clears it or an action replaces it.
    notice: str = ""
    _last_width: int = field(default=80, repr=False)
    _render_key: tuple | None = field(default=None, repr=False)
    _render_cache: list[str] = field(default_factory=list, repr=False)
    _focus_cache: list = field(default_factory=list, repr=False)
    _last_errors: list[str] = field(default_factory=list, repr=False)

    # -- source --------------------------------------------------------------

    def set_source(self, source: str) -> None:
        """Replace the program (a finished answer, a replay, a new turn)."""
        self.source = source
        self.state = {}
        self._defaults = {}
        self.focus_index = 0
        self.notice = ""
        self._cursors.clear()
        self._choice_indices.clear()
        self._buffers.clear()
        self._history.clear()
        self._fetches.clear()
        self._fetch_targets.clear()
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
    def last_errors(self) -> list[str]:
        """What the most recent :meth:`render` could not make sense of.

        Parse problems first, then evaluation ones (an undefined ``$var``, an
        unknown ``@call``, an argument no component takes). A finished program
        that painted nothing also shows the first of these on its own row, so a
        host that ignores this list is not left with a blank block.
        """
        return list(self._last_errors)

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
        self._cursors.clear()
        self._choice_indices.clear()
        self._buffers.clear()
        self.notice = ""

    # -- history / state -------------------------------------------------------

    def _push_undo(self) -> None:
        self._history.append(copy.deepcopy(self.state))
        if len(self._history) > 50:
            self._history.pop(0)

    def undo(self) -> bool:
        """Restore the state from before the last change; True if one existed."""
        if not self._history:
            return False
        snapshot = self._history.pop()
        self.state.clear()
        self.state.update(snapshot)
        self._cursors.clear()
        self._buffers.clear()
        return True

    def save_state(self) -> dict:
        """A deep copy of ``$state`` a host can persist and restore later."""
        return copy.deepcopy(self.state)

    def load_state(self, state: dict) -> None:
        """Replace ``$state`` with a previously :meth:`save_state` snapshot."""
        self.state.clear()
        self.state.update(copy.deepcopy(state))
        self._history.clear()
        self._cursors.clear()
        self._buffers.clear()
        self.notice = ""

    def clear_notice(self) -> None:
        self.notice = ""

    # -- painting --------------------------------------------------------------

    def render(
        self, width: int, *, streaming: bool = False, interactive: bool = False
    ) -> list[str]:
        width = max(1, int(width))
        self._last_width = width
        self._ensure_parsed()
        assert self._program is not None
        if "root" not in self._program.defs:
            self._last_errors = list(self._program.errors)
            return self._nothing_rows(streaming)
        cache_key = (
            self._tree_version,
            tuple(sorted((k, type(v), v) for k, v in self.state.items())),
            width,
            streaming,
            interactive,
            self.focus_index,
            self._hover_index,
            tuple(sorted(self._cursors.items())),
            tuple(sorted(self._choice_indices.items())),
            tuple(sorted(self._buffers.items())),
            tuple(sorted(self._fetches.items())),
            self.notice,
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
            cursors=self._cursors,
            indices=self._choice_indices,
            buffers=self._buffers,
            fetches=self._fetches,
        )
        renderer = _Renderer(ctx)
        rows = renderer.render(root_value, width)
        self._focusables = ctx.focusables
        if self.focus_index >= len(self._focusables):
            self.focus_index = max(0, len(self._focusables) - 1)
        if self._hover_index >= len(self._focusables):
            self._hover_index = -1
        # Undefined references mid-stream are expected (definitions arrive
        # later), so they are recorded rather than raised: ``last_errors`` is
        # the host's completion signal, and a finished program that paints
        # nothing says why on its own row instead of leaving a blank block.
        problems = [*self._program.errors, *sorted(evaluator.errors), *sorted(ctx.errors)]
        self._last_errors = problems
        end = len(rows)
        while end and not rows[end - 1]:
            end -= 1
        rows = rows[:end]
        if not rows:
            rows = self._nothing_rows(streaming)
        if self.notice:
            notice = ansi.clip_ellipsis(self.notice, width)
            rows.append(f"{_theme.current().dim_style}{notice}{ansi.RESET}")
        self._render_key = cache_key
        self._render_cache = list(rows)
        self._focus_cache = list(ctx.focusables)
        return rows

    def _nothing_rows(self, streaming: bool) -> list[str]:
        """One dim row naming the first problem, when a finished page is blank.

        Mid-stream a page is *expected* to be blank until its definitions
        arrive, so nothing is painted then; an empty program is blank because
        it is empty, not broken.
        """
        if streaming or not self._program:
            return []
        if self._last_errors:
            reason = self._last_errors[0]
        elif self._program.defs:
            reason = "root rendered nothing"
        else:
            return []
        note = ansi.clip_ellipsis(f"⚠ genui: {reason}", self._last_width)
        return [f"{_theme.current().dim_style}{note}{ansi.RESET}"]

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
                value = evaluator.eval(args[1], local, cache)
                self._push_undo()
                self.state[args[0][1]] = value
                self._buffers.pop(args[0][1], None)
        elif step.name == "Reset":
            self._push_undo()
            for arg in args:
                if arg[0] == "var":
                    self.state[arg[1]] = copy.deepcopy(self._defaults.get(arg[1]))
                    self._buffers.pop(arg[1], None)
        elif step.name == "ToAssistant":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            context = evaluator.eval(args[1], local, cache) if len(args) > 1 else None
            self._pending.append({"kind": "assistant", "text": text, "context": _unwrap(context)})
            self.notice = "\u2192 Sent to assistant"
        elif step.name == "CopyToClipboard":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            self._pending.append({"kind": "copy", "text": text, "context": None})
            self.notice = "\u2713 Copied to clipboard"
            try:
                from ctx.term import clipboard

                clipboard.copy_text(text)
            except Exception:
                logger.debug("clipboard copy failed", exc_info=True)
        elif step.name == "OpenUrl":
            url = _str(evaluator.eval(args[0], local, cache)) if args else ""
            if url.startswith(("http://", "https://")):
                self._pending.append({"kind": "open_url", "text": url, "context": None})
                self.notice = f"\u2197 Opening {url}"
        elif step.name == "Reveal":
            path = _str(evaluator.eval(args[0], local, cache)) if args else ""
            if path:
                self._pending.append({"kind": "reveal", "text": path, "context": None})
                self.notice = f"\u2197 Opened {path}"
        elif step.name == "Export":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            filename = _str(evaluator.eval(args[1], local, cache)) if len(args) > 1 else ""
            filename = filename or "export.txt"
            self._pending.append({"kind": "export", "text": text, "context": filename})
            self.notice = f"\u2193 Exported {filename}"
        elif step.name == "Prefill":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            self._pending.append({"kind": "prefill", "text": text, "context": None})
            self.notice = "\u2713 Draft ready"
        elif step.name == "Ask":
            text = _str(evaluator.eval(args[0], local, cache)) if args else ""
            self._pending.append({"kind": "ask", "text": text, "context": None})
            self.notice = "\u2192 Sent"
        elif step.name == "Fetch":
            self._request_fetch(step, evaluator, local, cache)

    # -- fetching ------------------------------------------------------------

    def _request_fetch(
        self, step: _ActionStep, evaluator: _Evaluator, local: dict, cache: dict
    ) -> None:
        """Queue a ``@Fetch`` for the host, and mark its source as loading.

        The page never touches the network itself: like every other action, a
        fetch leaves through :meth:`drain_actions` and the host answers with
        :meth:`resolve_fetch`. A second fetch of a source still in flight is
        dropped -- the first answer is the one the page is waiting on.
        """
        args = step.args
        source = _str(evaluator.eval(args[0], local, cache)) if args else ""
        # Action arguments arrive as AST nodes, not evaluated values: a bare
        # ``$rows`` is the ``("var", "rows")`` node, and that is the binding
        # the answer should be written into.
        target = ""
        if len(args) > 1 and isinstance(args[1], tuple) and args[1] and args[1][0] == "var":
            target = str(args[1][1])
        if not source:
            return
        if self._fetches.get(source) == "pending":
            return
        self._fetches[source] = "pending"
        if target:
            self._fetch_targets[source] = target
        self._pending.append(
            {"kind": "fetch", "text": source, "context": {"into": target or None}}
        )
        self.notice = f"\u21bb Fetching {source}"

    @property
    def fetch_pending(self) -> dict:
        """Source -> binding for every fetch the host has not answered yet."""
        return {
            source: self._fetch_targets.get(source)
            for source, status in self._fetches.items()
            if status == "pending"
        }

    def fetch_status(self, source: str) -> str:
        """``"pending"``, an error message, or empty once a value has landed."""
        return self._fetches.get(source, "")

    def resolve_fetch(self, source: str, value: object) -> None:
        """Hand a source's answer back to the page, writing it into its binding."""
        target = self._fetch_targets.pop(source, "")
        self._fetches.pop(source, None)
        if target:
            self._push_undo()
            self.state[target] = value
            self._buffers.pop(target, None)
        self.notice = ""

    def fail_fetch(self, source: str, message: str) -> None:
        """Make a source's failure visible on the page instead of leaving it loading."""
        self._fetches[source] = message or "fetch failed"
        self.notice = f"\u26a0 {source}: {message or 'fetch failed'}"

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
            self._push_undo()
            self.state[item.binding] = not _truthy(self.state.get(item.binding))
            return True
        if item.kind == "multiselect" and item.binding:
            self._toggle_multiselect(item)
            return True
        return True

    # -- keys --------------------------------------------------------------------

    def handle_key(self, key: str) -> bool:
        """Route one ``ctx.term.keys`` event; True when the widget consumed it."""
        if not self._focusables:
            self.render(self._last_width, interactive=True)
        if not self._focusables:
            return False
        if key == "ctrl+z":
            return self.undo()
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

        if item.kind == "multiselect":
            if not item.options:
                return True
            if key in ("up", "left", "down", "right"):
                delta = 1 if key in ("down", "right") else -1
                idx = (item.index + delta) % len(item.options)
                item.index = idx
                if item.binding is not None:
                    self._choice_indices[item.binding] = idx
                return True
            if key in ("enter", " "):
                self._toggle_multiselect(item)
                return True
            return False

        if item.kind in ("stepper", "rating") and item.binding:
            if key not in ("left", "right", "up", "down"):
                return False
            self._step_number(item, 1 if key in ("right", "up") else -1)
            return True

        if item.kind == "slider" and item.binding:
            if key not in ("left", "right", "up", "down"):
                return False
            self._step_slider(item, 1 if key in ("right", "up") else -1)
            return True

        if item.kind in ("select", "segmented", "radiogroup") and item.binding:
            if key not in ("left", "right", "up", "down"):
                return False
            if not item.options:
                return True
            current = self.state.get(item.binding)
            index = next((i for i, (v, _t, _d) in enumerate(item.options) if v == current), 0)
            delta = 1 if key in ("right", "down") else -1
            self._push_undo()
            self.state[item.binding] = item.options[(index + delta) % len(item.options)][0]
            self._buffers.pop(item.binding, None)
            return True

        if item.kind in ("input", "textarea"):
            if not item.binding:
                if (
                    key
                    in (
                        "backspace",
                        "delete",
                        "left",
                        "right",
                        "home",
                        "end",
                        "ctrl+a",
                        "ctrl+e",
                        "ctrl+u",
                    )
                    or len(key) == 1
                    or key.startswith("paste:")
                ):
                    return True
                if item.kind == "input" and key in ("enter", "down"):
                    return cycle(1)
                if item.kind == "input" and key == "up":
                    return cycle(-1)
                return False
            if item.binding in self._buffers:
                text = self._buffers[item.binding]
            else:
                text = _str(self.state.get(item.binding))
            cursor = self._cursors.get(item.binding)
            if cursor is None or cursor > len(text):
                cursor = len(text)
            cursor = max(0, cursor)
            if key == "backspace":
                if cursor == 0:
                    return True
                new_text, new_cursor = text[: cursor - 1] + text[cursor:], cursor - 1
            elif key in ("delete", "ctrl+d"):
                if cursor >= len(text):
                    return True
                new_text, new_cursor = text[:cursor] + text[cursor + 1 :], cursor
            elif key in ("home", "ctrl+a"):
                self._cursors[item.binding] = 0
                return True
            elif key in ("end", "ctrl+e"):
                self._cursors[item.binding] = len(text)
                return True
            elif key == "left":
                self._cursors[item.binding] = max(0, cursor - 1)
                return True
            elif key == "right":
                self._cursors[item.binding] = min(len(text), cursor + 1)
                return True
            elif key == "ctrl+u":
                if not text:
                    return True
                new_text, new_cursor = "", 0
            elif key.startswith("paste:"):
                pasted = key[6:]
                if item.kind == "input":
                    pasted = pasted.replace("\n", " ").replace("\r", "")
                if item.input_type == "number":
                    pasted = "".join(ch for ch in pasted if ch in "0123456789.-")
                new_text = text[:cursor] + pasted + text[cursor:]
                new_cursor = cursor + len(pasted)
            elif key == "enter":
                if item.kind == "textarea":
                    new_text = text[:cursor] + "\n" + text[cursor:]
                    new_cursor = cursor + 1
                else:
                    return cycle(1)
            elif key in ("down", "up"):
                if item.kind == "textarea":
                    self._cursors[item.binding] = _move_line(
                        text, cursor, 1 if key == "down" else -1
                    )
                    return True
                return cycle(1 if key == "down" else -1)
            elif len(key) == 1:
                if item.input_type == "number" and key not in "0123456789.-":
                    return True
                new_text = text[:cursor] + key + text[cursor:]
                new_cursor = cursor + 1
            else:
                return False
            self._push_undo()
            self._buffers[item.binding] = new_text
            self._set_input(item, new_text)
            self._cursors[item.binding] = new_cursor
            return True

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

    def _set_slider_col(self, item: _Focusable, col: int, *, record: bool = True) -> bool:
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
        if changed and (record or not self._drag_recorded):
            self._push_undo()
            self._drag_recorded = True
        self.state[item.binding] = new_value
        self._buffers.pop(item.binding, None)
        return changed

    def _cycle_choice(self, item: _Focusable, delta: int) -> bool:
        if item.binding is None or not item.options:
            return False
        current = self.state.get(item.binding)
        index = next(
            (i for i, (value, _text, _desc) in enumerate(item.options) if value == current), 0
        )
        self._push_undo()
        self.state[item.binding] = item.options[(index + delta) % len(item.options)][0]
        self._buffers.pop(item.binding, None)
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
        if changed:
            self._push_undo()
        self.state[item.binding] = new_value
        self._buffers.pop(item.binding, None)
        return changed

    def _step_number(self, item: _Focusable, delta: int) -> bool:
        if item.binding is None:
            return False
        current = _num(self.state.get(item.binding)) or 0.0
        value = current + delta * (item.step or 1.0)
        if item.minimum is not None:
            value = max(item.minimum, value)
        if item.maximum is not None:
            value = min(item.maximum, value)
        new_value = _tidy_number(value)
        changed = new_value != self.state.get(item.binding)
        if changed:
            self._push_undo()
        self.state[item.binding] = new_value
        self._buffers.pop(item.binding, None)
        return changed

    def _toggle_multiselect(self, item: _Focusable) -> None:
        if item.binding is None or not item.options:
            return
        idx = max(0, min(len(item.options) - 1, item.index))
        value = item.options[idx][0]
        current = self.state.get(item.binding)
        values = list(current) if isinstance(current, list) else []
        self._push_undo()
        values = [v for v in values if v != value] if value in values else [*values, value]
        self.state[item.binding] = values
        self._buffers.pop(item.binding, None)

    def handle_mouse(self, action: str, row: int, col: int) -> bool:
        """Route one mouse report (0-based row/col in the rendered frame).

        ``action`` is a ``ctx.term.keys`` mouse verb: ``left``/``middle``/
        ``right`` (press), ``release``, ``move``, ``hover``,
        ``wheelup``/``wheeldown`` -- see :func:`parse_mouse_event`. Pressing
        a widget focuses it and applies it: sliders take their value from the
        column (and drag via ``move`` while held), segmented/radio/select pick
        the clicked option, buttons and checkboxes activate. Wheel over a
        widget steps it. Returns whether the widget consumed the event.
        """
        if not self._focusables:
            self.render(self._last_width, interactive=True)
        if not self._focusables:
            return False
        index = self._widget_at(row, col)
        if action == "hover":
            hover = index if index is not None else -1
            changed = hover != self._hover_index
            self._hover_index = hover
            return changed
        if action == "move":
            if self._mouse_down and 0 <= self.focus_index < len(self._focusables):
                focused = self._focusables[self.focus_index]
                if focused.kind == "slider":
                    # Dragging follows the column even off the track row; the
                    # whole drag is one undo step, recorded on the press.
                    return self._set_slider_col(focused, col, record=False)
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
            if item.kind in ("stepper", "rating"):
                return self._step_number(item, delta)
            if item.kind in ("select", "segmented", "radiogroup"):
                return self._cycle_choice(item, delta)
            if item.kind == "multiselect" and item.options and item.binding is not None:
                idx = (item.index + delta) % len(item.options)
                item.index = idx
                self._choice_indices[item.binding] = idx
                return True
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
            self._drag_recorded = False
            changed = self._set_slider_col(item, col)
            if changed:
                self._drag_recorded = True
            return changed
        if item.segments and row == item.segment_row:
            for start, end, value in item.segments:
                if start <= col < end and item.binding is not None:
                    if item.kind == "stepper":
                        self._step_number(item, int(value))
                    elif item.kind == "rating":
                        if _num(self.state.get(item.binding)) != value:
                            self._push_undo()
                            self.state[item.binding] = _tidy_number(float(value))
                            self._buffers.pop(item.binding, None)
                    else:
                        self._push_undo()
                        self.state[item.binding] = value
                        self._buffers.pop(item.binding, None)
                    return True
            return True
        if item.segments and item.kind != "select":
            return True  # segmented/pills: clicked the widget, missed a segment
        if item.kind == "multiselect" and item.option_rows:
            for row_start, row_end, value in item.option_rows:
                if row_start <= row < row_end and item.binding is not None:
                    idx = next(
                        (i for i, opt in enumerate(item.options) if opt[0] == value), item.index
                    )
                    item.index = idx
                    self._choice_indices[item.binding] = idx
                    self._toggle_multiselect(item)
                    return True
            return True
        if item.kind == "radiogroup" and item.option_rows:
            for row_start, row_end, value in item.option_rows:
                if row_start <= row < row_end and item.binding is not None:
                    self._push_undo()
                    self.state[item.binding] = value
                    self._buffers.pop(item.binding, None)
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
    """A readable slider step: about ten positions on a 1-2-5 scale."""
    if item.minimum is None or item.maximum is None or item.maximum <= item.minimum:
        return 1.0
    span = item.maximum - item.minimum
    integer_bounds = (
        float(item.minimum).is_integer() and float(item.maximum).is_integer() and span >= 2
    )
    target = 10.0
    exponent = math.floor(math.log10(span / target))
    candidates = sorted(
        {
            multiplier * (10.0**power)
            for power in (exponent - 1, exponent, exponent + 1)
            for multiplier in (1, 2, 5)
        }
    )
    if integer_bounds:
        whole = [c for c in candidates if c >= 1 and float(c).is_integer()]
        for candidate in whole:
            if span / candidate <= target + 2:
                return float(candidate)
        return float(max(1.0, round(span / target)))
    for candidate in candidates:
        if span / candidate <= target + 2:
            return float(candidate)
    return float(candidates[-1])


def _tidy_number(value: float) -> object:
    return int(value) if float(value).is_integer() else round(value, 6)


def _move_line(text: str, cursor: int, delta: int) -> int:
    """Move a textarea cursor one line up (-1) or down (+1), keeping the column."""
    lines = text.split("\n")
    line_idx = text[:cursor].count("\n")
    line_start = text.rfind("\n", 0, cursor) + 1
    col = cursor - line_start
    target = line_idx + delta
    if target < 0:
        return 0
    if target >= len(lines):
        return len(text)
    target_start = sum(len(line) + 1 for line in lines[:target])
    return target_start + min(col, len(lines[target]))
