"""The compaction card: live on both compact paths, settled in the transcript."""

import asyncio
import time
from types import SimpleNamespace
from typing import Any, cast

import ctx.code.app as app_module
from ctx.code.app import VxApp, _graft_commands
from ctx.code.commands import CommandsMixin
from ctx.code.tui import blocks
from ctx.core.compaction import SUMMARY_SECTIONS, SummaryProgress
from ctx.core.events import (
    CompactionEndEvent,
    CompactionProgressEvent,
    CompactionStartEvent,
    InterruptedEvent,
)
from ctx.protocol.types import AssistantMessage, StopReason, TextContent, TextPart, UserMessage
from ctx.term import ansi
from ctx.term.terminal import Terminal

SECTIONS = SUMMARY_SECTIONS[:3]
SUMMARY = (
    "## 1. Objective & Constraints\n\n- Finish the thing in `x.py`.\n\n"
    '## 2. All User Messages\n\n- "Finish the thing."'
)


def stripped(card: blocks.CompactionCard, width: int = 80) -> list[str]:
    return [ansi.strip_ansi(row) for row in card.rows(width)]


class StubTerminal:
    _fd = -1

    def size(self) -> tuple[int, int]:
        return 24, 100

    def write(self, data: str) -> None:
        pass

    def enter(self) -> None:
        pass

    def exit(self) -> None:
        pass


def make_app() -> VxApp:
    # Slash commands graft onto VxApp on the first "/" in production; the
    # manual-compact tests call them directly, so graft up front.
    _graft_commands(VxApp, CommandsMixin)
    app = VxApp(cwd="/tmp", terminal=cast(Terminal, StubTerminal()))
    app._ready = asyncio.Event()
    app._ready.set()
    app._draw = lambda *args, **kwargs: None
    return app


class TestCardRows:
    def test_compacting_shows_the_section_checklist_and_live_figures(self):
        card = blocks.CompactionCard(
            compacting=True,
            started=time.monotonic(),
            before=194_250,
            window=200_000,
            chars=1_234,
            sections=SECTIONS,
            sections_started=SECTIONS[:1],
            trigger="overflow",
        )
        out = stripped(card)
        text = "\n".join(out)
        assert "SUMMARY: COMPACTED CONTEXT" in out[0]
        assert "auto · overflow" in out[0]
        assert "✓ 1. Objective & Constraints" in text
        assert "· 2. All User Messages" in text
        assert "189.7k tokens in context · 1,234 chars written" in text
        assert "194,250 / 200,000 used · 97% of window" in text
        assert "sections" not in out[-1]

    def test_compacting_foot_carries_elapsed_while_waiting(self):
        card = blocks.CompactionCard(
            compacting=True,
            started=time.monotonic() - 65,
            before=1000,
            sections=SECTIONS,
            sections_started=SECTIONS[:1],
        )
        foot = stripped(card)[-1]
        assert "sections" not in foot
        assert any(f"{s}s" in foot for s in (64, 65, 66))

    def test_finished_shows_the_summary_with_gaps_and_final_figures(self):
        card = blocks.CompactionCard(
            text=SUMMARY,
            compacting=False,
            before=194_250,
            after=24_150,
            window=200_000,
            elapsed=7.3,
            sections=SECTIONS,
        )
        out = stripped(card)
        text = "\n".join(out)
        assert "-166.1k tokens" in out[0]
        assert "1. Objective & Constraints" in text
        assert "• Finish the thing in x.py." in text
        first = next(i for i, row in enumerate(out) if row.startswith("│ 1."))
        second = next(i for i, row in enumerate(out) if row.startswith("│ 2."))
        assert any(not row.strip("│ ") for row in out[first + 1 : second])  # the gap row
        assert "189.7k → 23.6k tokens (12.4% retained · 87.6% reduction)" in text
        assert "24,150 / 200,000 used · 12% of window" in text
        assert out[-1].startswith("╰─ compacted in 7.3s")

    def test_aborted_shows_only_the_reason(self):
        card = blocks.CompactionCard(
            compacting=False, aborted=True, reason="provider exploded", before=1000
        )
        out = stripped(card)
        text = "\n".join(out)
        assert "aborted" in out[0]
        assert "provider exploded" in text
        assert "Metrics:" not in text
        assert "Usage:" not in text

    def test_a_replayed_card_without_counts_invents_no_figures(self):
        card = blocks.CompactionCard(text=SUMMARY, compacting=False, before=0, after=None)
        text = "\n".join(stripped(card))
        assert "Metrics:" not in text
        assert "Usage:" not in text
        assert "tokens" not in text.splitlines()[0]

    def test_rows_fit_the_box_at_every_width(self):
        cards = [
            blocks.CompactionCard(
                compacting=True,
                started=time.monotonic(),
                before=194_250,
                window=200_000,
                chars=50_000,
                sections=SUMMARY_SECTIONS,
                sections_started=SUMMARY_SECTIONS[:5],
                trigger="overflow",
            ),
            blocks.CompactionCard(
                text=SUMMARY, compacting=False, before=194_250, after=24_150, window=200_000
            ),
            blocks.CompactionCard(compacting=False, aborted=True, reason="x" * 200, before=10),
            blocks.CompactionCard(text=SUMMARY, compacting=False, before=0, after=None),
        ]
        for card in cards:
            for width in range(40, 130, 10):
                for row in card.rows(width):
                    assert ansi.width(row) <= width - 2, (width, ansi.strip_ansi(row))


class TestAutoCompactionEvents:
    def test_start_progress_end_draws_one_settled_card(self):
        app = make_app()
        app._handle_event(
            CompactionStartEvent(tokens_before=194_250, context_window=200_000, trigger="overflow")
        )
        card = app._compaction_card
        assert card is not None and card.compacting
        assert card in app.viewport.blocks
        assert card.sections == SUMMARY_SECTIONS

        app._handle_event(
            CompactionProgressEvent(
                chars=999,
                sections_started=[SUMMARY_SECTIONS[0], SUMMARY_SECTIONS[1]],
                text="## 1. Objective & Constraints\n\n- Finish the thi",
            )
        )
        assert card.chars == 999
        assert len(card.sections_started) == 2
        assert card.text == "## 1. Objective & Constraints\n\n- Finish the thi"
        streamed = "\n".join(stripped(card))
        assert "sections" not in streamed
        # The arriving text itself streams in the body, caret and all,
        # instead of the checklist.
        assert "Finish the thi" in streamed
        assert "▏" in streamed
        assert "· 3. Environment" not in streamed

        app._handle_event(
            CompactionEndEvent(tokens_before=194_250, tokens_after=24_150, summary=SUMMARY)
        )
        assert app._compaction_card is None
        assert card in app.viewport.blocks and not card.compacting and not card.aborted
        assert card.after == 24_150 and card.text == SUMMARY
        text = "\n".join(stripped(card))
        assert "12.4% retained" in text
        # The old one-line notices are gone: the card is the record now.
        assert not any(
            isinstance(b, blocks.Notice) and "context compacted" in b.body
            for b in app.viewport.blocks
        )

    def test_an_aborted_end_without_a_start_still_leaves_a_card(self):
        app = make_app()
        app._handle_event(CompactionEndEvent(tokens_before=1000, aborted=True, reason="boom"))
        cards = [b for b in app.viewport.blocks if isinstance(b, blocks.CompactionCard)]
        assert len(cards) == 1 and cards[0].aborted and cards[0].reason == "boom"

    def test_ticker_touch_keeps_a_waiting_card_repainting(self):
        app = make_app()
        app._handle_event(
            CompactionStartEvent(tokens_before=1000, context_window=200_000, trigger="overflow")
        )
        app.viewport.lines(80)  # settle the dirty flag from the start event
        assert not app.viewport._dirty
        app._compaction_touch_at = 0.0
        app._touch_live_compaction()
        assert app.viewport._dirty  # spinner/elapsed repaint between progress events
        app.viewport.lines(80)
        app._touch_live_compaction()  # throttled: no repaint within 0.25s
        assert not app.viewport._dirty

    def test_interrupting_mid_compaction_settles_the_card(self):
        app = make_app()
        app._handle_event(
            CompactionStartEvent(tokens_before=1000, context_window=200_000, trigger="overflow")
        )
        app._handle_event(InterruptedEvent())
        card = app._compaction_card
        assert card is None or not card.compacting
        settled = [b for b in app.viewport.blocks if isinstance(b, blocks.CompactionCard)]
        assert settled and settled[0].aborted and settled[0].reason == "interrupted"


class TestManualCompactCommand:
    def _fake_runtime(self, app: VxApp) -> list[str]:
        seen: list[str] = []

        async def compact_now(instructions=None, on_progress=None):
            if on_progress is not None:
                on_progress(
                    SummaryProgress(
                        chars=10,
                        sections_started=[SUMMARY_SECTIONS[0]],
                        delta="## 1. Objective & Constraints\n\n",
                    )
                )
                on_progress(
                    SummaryProgress(
                        chars=42,
                        sections_started=[SUMMARY_SECTIONS[0], SUMMARY_SECTIONS[1]],
                        delta="- Finish the thi",
                    )
                )
                seen.append(app._compaction_card.text if app._compaction_card else "")
            return SimpleNamespace(tokens_before=100_000, tokens_after=12_000, summary=SUMMARY)

        app.runtime = cast(
            Any,
            SimpleNamespace(
                session=SimpleNamespace(all_messages=[object()]), compact_now=compact_now
            ),
        )
        app._context_used = 99_999
        app._context_total = 200_000
        app._refresh_stats = lambda force=False: None  # type: ignore[method-assign]
        return seen

    def test_do_compact_settles_a_manual_card(self):
        app = make_app()
        seen = self._fake_runtime(app)
        asyncio.run(app._do_compact(""))
        cards = [b for b in app.viewport.blocks if isinstance(b, blocks.CompactionCard)]
        assert len(cards) == 1
        card = cards[0]
        assert not card.compacting and not card.aborted
        assert card.trigger == "manual"
        assert card.chars == 42 and len(card.sections_started) == 2
        # Both delta pieces reached the card while it was still writing.
        assert seen == ["## 1. Objective & Constraints\n\n- Finish the thi"]
        text = "\n".join(stripped(card))
        assert "manual · /compact" not in text.splitlines()[0]  # settled: freed figure instead
        assert "-88.0k tokens" in card.rows(80)[0] or card.before - (card.after or 0) == 88_000
        assert "12,000 / 200,000 used" in text
        notices = [b.body for b in app.viewport.blocks if isinstance(b, blocks.Notice)]
        assert not any("compacted" in body or "compacting the context" in body for body in notices)

    def test_prompt_during_manual_compaction_waits_for_usage_refresh(self, monkeypatch):
        monkeypatch.setattr(app_module, "asyncio", asyncio, raising=False)
        app = make_app()
        app._events = asyncio.Queue()
        compact_started = asyncio.Event()
        finish_compaction = asyncio.Event()
        prompts: list[str] = []

        class Agent:
            async def run(self, prompt, **kwargs):
                prompts.append(prompt)
                if False:
                    yield None

        agent = Agent()

        async def compact_now(instructions=None, on_progress=None):
            compact_started.set()
            await finish_compaction.wait()
            return SimpleNamespace(tokens_before=100_000, tokens_after=12_000, summary=SUMMARY)

        session = SimpleNamespace(
            all_messages=[object()],
            token_totals=lambda: SimpleNamespace(
                context_tokens=12_000, input_tokens=12_000, cache_read_tokens=0, output_tokens=0
            ),
        )
        app.runtime = cast(
            Any,
            SimpleNamespace(
                session=session, compact_now=compact_now, prepare_for_run=lambda: agent
            ),
        )
        app._context_used = 99_999
        app._context_total = 200_000

        async def run() -> None:
            compact_task = asyncio.create_task(app._do_compact(""))
            await compact_started.wait()
            app._enqueue_or_run("sent during compaction")
            assert list(app._pending_queue) == ["sent during compaction"]
            assert not app._is_running
            finish_compaction.set()
            await compact_task
            assert app._context_used == 12_000
            await asyncio.sleep(0)
            assert prompts == ["sent during compaction"]

        asyncio.run(run())

    def test_manual_compact_streams_text_as_the_provider_returns_it(self):
        # The real chain: generate_summary's per-token on_delta -> the
        # _do_compact callback's accumulation -> the card, mid-flight.
        app = make_app()
        pieces = [
            "## 1. Objective & Constraints\n\n",
            "- Finish the thi",
            'ng in `x.py`.\n\n## 2. All User Messages\n\n- "go"',
        ]
        seen: list[str] = []

        class Provider:
            name = "fake"

            async def stream(self, messages, **kwargs):
                async def gen():
                    for piece in pieces:
                        seen.append(app._compaction_card.text if app._compaction_card else "")
                        yield TextPart(text=piece)
                        await asyncio.sleep(0.35)

                return gen()

        async def compact_now(instructions=None, on_progress=None):
            from ctx.core.compaction import generate_summary

            summary = await generate_summary(
                [UserMessage(content="hi")], Provider(), on_delta=on_progress
            )
            return SimpleNamespace(tokens_before=100_000, tokens_after=12_000, summary=summary)

        app.runtime = cast(
            Any,
            SimpleNamespace(
                session=SimpleNamespace(all_messages=[object()]), compact_now=compact_now
            ),
        )
        app._context_used = 99_999
        app._context_total = 200_000
        app._refresh_stats = lambda force=False: None  # type: ignore[method-assign]
        asyncio.run(app._do_compact(""))
        # Before the first piece, after piece 1, after piece 2: the card
        # already held the accumulated text while the provider streamed.
        assert seen[0] == ""
        assert seen[1] == pieces[0]
        assert seen[2] == pieces[0] + pieces[1]
        cards = [b for b in app.viewport.blocks if isinstance(b, blocks.CompactionCard)]
        assert cards and cards[0].text == "".join(pieces) and not cards[0].compacting

    def test_the_slash_command_needs_no_notice_to_open_the_card(self):
        app = make_app()
        self._fake_runtime(app)

        async def run_command() -> None:
            app._handle_compact_command("")
            await asyncio.sleep(0.05)

        asyncio.run(run_command())
        cards = [b for b in app.viewport.blocks if isinstance(b, blocks.CompactionCard)]
        assert cards and not cards[0].compacting


class TestHistoryReplay:
    def test_the_compacted_pair_replays_as_a_card(self):
        app = make_app()
        framing = (
            "[Context compacted — conversation history summarized above."
            " Continue working on the task.]"
        )
        app._render_history_messages(
            [
                UserMessage(content=framing),
                AssistantMessage(content=[TextContent(text=SUMMARY)], stop_reason=StopReason.STOP),
                UserMessage(content="next question"),
            ]
        )
        cards = [b for b in app.viewport.blocks if isinstance(b, blocks.CompactionCard)]
        assert len(cards) == 1 and cards[0].text == SUMMARY and not cards[0].compacting
        turns = [b for b in app.viewport.blocks if isinstance(b, blocks.UserTurn)]
        assert [t.text for t in turns] == ["next question"]
        assert not any(
            isinstance(b, blocks.Assistant) and "Objective" in b.text for b in app.viewport.blocks
        )


class TestStreamingBody:
    """The compacting card lays out the growing handoff incrementally, exactly."""

    DOC = (
        "## 1. Objective & Constraints\n\n- Finish the thing in `x.py`.\n\n"
        "```python\nvalue = 1\n\nother = 2\n```\n\n"
        "- a bullet\n- another bullet\n\n"
        "Closing paragraph."
    )

    def test_streamed_body_matches_a_whole_render_at_every_prefix(self):
        from ctx.term import markdown

        card = blocks.CompactionCard(
            text="", compacting=True, started=time.monotonic(), before=1000, window=4000
        )
        box = max(24, 80 - 2)
        inner = max(1, box - 4)
        for end in range(0, len(self.DOC) + 1, 3):
            card.text = self.DOC[:end]
            caret = "▏" if card.text and not card.text.endswith("\n") else ""
            got = card._stream.rows(card.text, inner, suffix=caret)
            assert got == markdown.render(card.text + caret, inner, streaming=True), end

    def test_a_streamed_fence_lays_each_line_out_once(self, monkeypatch):
        from ctx.term.markdown import code as md_code

        calls = 0
        original = md_code._block_state

        def counted(line, grammar, state=md_code._BLOCK_NONE):
            nonlocal calls
            calls += 1
            return original(line, grammar, state)

        monkeypatch.setattr(md_code, "_block_state", counted)
        doc = "```python\n" + "".join(f"x_{i} = {i}\n" for i in range(80))
        card = blocks.CompactionCard(
            text="", compacting=True, started=time.monotonic(), before=1000, window=4000
        )
        for end in range(0, len(doc) + 1, 9):
            card.text = doc[:end]
            card.rows(80)
        assert calls < 1200
