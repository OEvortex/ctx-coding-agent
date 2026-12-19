"""DeepAI request hooks: no per-request OS probes, thread hops or no-op work."""

import asyncio

import pytest
from ctx.ai import provider_hooks
from ctx.ai.oauth.deepai import hooks, machine
from ctx.ai.oauth.deepai.credentials import DeepAICredentials


@pytest.fixture(autouse=True)
def _clean_listeners():
    provider_hooks.reset_listeners()
    yield
    provider_hooks.reset_listeners()


class TestMachineProbe:
    def test_the_os_probe_runs_once_per_process(self, monkeypatch):
        monkeypatch.setattr(machine, "_RAW_MACHINE_ID", None)
        monkeypatch.delenv("DEEPAI_MACHINE_ID", raising=False)
        calls: list[int] = []
        monkeypatch.setattr(machine, "_detect_machine_raw", lambda: calls.append(1) or "raw-id")

        expected = machine.machine_fingerprint("raw-id")
        assert machine.get_machine_id() == expected
        assert machine.get_machine_id() == expected
        assert len(calls) == 1

    def test_an_env_override_still_skips_the_probe(self, monkeypatch):
        monkeypatch.setattr(machine, "_RAW_MACHINE_ID", None)
        monkeypatch.setenv("DEEPAI_MACHINE_ID", "raw-override")

        def boom():
            raise AssertionError("the OS probe must not run with an override")

        monkeypatch.setattr(machine, "_detect_machine_raw", boom)
        assert machine.get_machine_id() == machine.machine_fingerprint("raw-override")


class TestHeadersHook:
    async def _run_hook(self, context):
        hooks.register_deepai_headers_listener()
        headers: dict = {}
        for listener in provider_hooks._headers_listeners:
            await listener(headers, context)
        return headers

    def test_a_due_check_in_is_the_only_one_that_runs(self, monkeypatch):
        creds = DeepAICredentials(api_key="k", machine_id="m")
        monkeypatch.setattr(hooks, "load_deepai_credentials", lambda: creds)
        monkeypatch.setattr(hooks, "needs_check_in", lambda c: False)
        ran: list[str] = []
        monkeypatch.setattr(hooks, "ensure_check_in", lambda c: ran.append("check-in"))

        headers = asyncio.run(self._run_hook({"provider": "deepai", "payload": {"a": 1}}))

        assert ran == []
        assert headers["Authorization"] is None

    def test_a_due_check_in_still_runs(self, monkeypatch):
        creds = DeepAICredentials(api_key="k", machine_id="m")
        monkeypatch.setattr(hooks, "load_deepai_credentials", lambda: creds)
        monkeypatch.setattr(hooks, "needs_check_in", lambda c: True)
        ran: list[str] = []
        monkeypatch.setattr(hooks, "ensure_check_in", lambda c: ran.append("check-in"))

        asyncio.run(self._run_hook({"provider": "deepai", "payload": {"a": 1}}))

        assert ran == ["check-in"]

    def test_other_providers_are_left_alone(self, monkeypatch):
        def boom():
            raise AssertionError("DeepAI work ran for another provider")

        monkeypatch.setattr(hooks, "load_deepai_credentials", boom)
        headers = asyncio.run(self._run_hook({"provider": "openai", "payload": {}}))
        assert headers == {}
