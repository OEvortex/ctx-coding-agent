"""Web tool: result parsing and fetch validation (HTTP mocked)."""

import json

import pytest
from ctx.code.tools import web
from ctx.code.tools.web import WebParams, WebTool, _exa_text, _fetch


class TestExaText:
    def test_extracts_first_text(self):
        data = {"result": {"content": [{"text": "answer"}]}}
        assert _exa_text(data) == "answer"

    def test_empty_content_none(self):
        assert _exa_text({"result": {"content": []}}) is None
        assert _exa_text({}) is None


class TestFetch:
    def test_rejects_non_http(self):
        result = _fetch("ftp://x")
        assert not result.success
        assert "http" in (result.result or "")

    def test_parallel_markdown_extraction(self, monkeypatch):
        payload = json.dumps(
            {
                "extract_id": "extract_1",
                "results": [
                    {
                        "url": "https://example.com",
                        "title": "Example",
                        "excerpts": ["# Hello", "body"],
                    }
                ],
                "errors": [],
                "session_id": "session_1",
            }
        )
        monkeypatch.setattr(
            web, "_fetch_parallel", lambda url: (web._parallel_fetch_markdown(payload, url), None)
        )
        result = _fetch("https://example.com")
        assert result.success
        assert "# Example" in (result.result or "")
        assert "# Hello" in (result.result or "")
        assert "extract_1" not in (result.result or "")
        assert "session_1" not in (result.result or "")

    def test_parallel_error(self, monkeypatch):
        monkeypatch.setattr(
            web, "_fetch_parallel", lambda url: (None, "Parallel fetch failed: boom")
        )
        result = _fetch("https://example.com")
        assert not result.success
        assert "boom" in (result.result or "")

    def test_fetch_truncates_long_page(self, monkeypatch):
        monkeypatch.setattr(
            web, "_fetch_parallel", lambda url: ("x" * (web.MAX_FETCH_CHARS + 10), None)
        )
        result = _fetch("https://example.com")
        assert result.success
        assert "truncated" in (result.result or "")


class TestExecute:
    @pytest.mark.asyncio
    async def test_search_empty_query_fails(self):
        result = await WebTool().execute(WebParams(query="   ", mode="search"))
        assert not result.success

    @pytest.mark.asyncio
    async def test_fetch_mode_dispatches(self, monkeypatch):
        seen = {}

        def fake_fetch(url):
            seen["url"] = url
            return web.ToolResult(success=True, result="ok")

        monkeypatch.setattr(web, "_fetch_parallel", lambda url: ("text", None))
        result = await WebTool().execute(WebParams(query="https://x.com", mode="fetch"))
        assert result.success

    @pytest.mark.asyncio
    async def test_a_pasted_url_is_fetched_not_searched(self, monkeypatch):
        # A model that leaves `mode` at its default and puts a URL in `query`
        # wants that page; searching for the URL answers a different question.
        fetched = []
        monkeypatch.setattr(
            web, "_fetch_parallel", lambda url: (fetched.append(url), ("ok", 0))[1]
        )

        def no_search(query):
            raise AssertionError(f"searched for a url: {query}")

        monkeypatch.setattr(web, "_search_exa", no_search)
        result = await WebTool().execute(WebParams(query="https://example.com/a"))
        assert result.success
        assert fetched == ["https://example.com/a"]

    @pytest.mark.asyncio
    async def test_a_plain_query_still_searches(self, monkeypatch):
        monkeypatch.setattr(web, "_search_exa", lambda query: ("results", None))
        result = await WebTool().execute(WebParams(query="python 3.14 release notes"))
        assert result.success
        assert "results" in (result.result or "")
