"""Persistent shell session: exit codes, streams, state, respawn."""

import asyncio
import os

import pytest
import pytest_asyncio
from ctx.agent.shell_session import ShellSession, find_shell


class TestFindShell:
    def test_a_shell_is_found_on_this_platform(self):
        info = find_shell()
        assert info is not None
        assert info.argv


@pytest_asyncio.fixture
async def session():
    shell_session = ShellSession()
    yield shell_session
    await shell_session.close()


class TestExec:
    @pytest.mark.asyncio
    async def test_stdout_and_stderr_stay_separate(self, session):
        result = await session.exec("printf out; printf err >&2")
        assert result.exit_code == 0
        assert result.stdout == "out"
        assert result.stderr == "err"
        assert result.cwd is not None

    @pytest.mark.asyncio
    async def test_nonzero_exit_code_is_the_commands(self, session):
        result = await session.exec("false")
        assert result.exit_code == 1
        assert not result.shell_died

    @pytest.mark.asyncio
    async def test_missing_command_is_127_with_stderr(self, session):
        result = await session.exec("definitely_not_a_real_command_xyz")
        assert result.exit_code == 127
        assert "definitely_not_a_real_command_xyz" in result.stderr

    @pytest.mark.asyncio
    async def test_on_stdout_streams_without_the_sentinel(self, session):
        chunks: list[str] = []
        result = await session.exec("printf 'one\\ntwo\\n'", on_stdout=chunks.append)
        assert result.stdout == "one\ntwo\n"
        assert "CTX_DONE" not in "".join(chunks)

    @pytest.mark.asyncio
    async def test_heredoc_still_feeds_the_command(self, session):
        result = await session.exec("cat <<'CTX_EOF'\nbody line\nCTX_EOF")
        assert result.exit_code == 0
        assert "body line" in result.stdout


class TestPersistence:
    @pytest.mark.asyncio
    async def test_cd_and_export_survive_between_calls(self, session, tmp_path):
        first = await session.exec(f"cd {tmp_path} && export CTX_MARKER=persisted")
        assert first.exit_code == 0
        second = await session.exec('printf "%s\\n%s\\n" "$CTX_MARKER" "$PWD"')
        assert "persisted" in second.stdout
        assert os.path.realpath(str(tmp_path)) in second.stdout

    @pytest.mark.asyncio
    async def test_cwd_param_moves_the_shell_and_sticks(self, session, tmp_path):
        await session.exec("pwd", cwd=str(tmp_path))
        result = await session.exec("pwd")
        assert os.path.realpath(str(tmp_path)) in result.stdout

    @pytest.mark.asyncio
    async def test_snapshot_env_reflects_exports(self, session):
        await session.exec("export CTX_SNAP=snap42")
        env = await session.snapshot_env()
        assert env is not None
        assert env.get("CTX_SNAP") == "snap42"

    @pytest.mark.asyncio
    async def test_current_cwd_follows_cd(self, session, tmp_path):
        await session.exec(f"cd {tmp_path}")
        assert os.path.realpath(session.current_cwd) == os.path.realpath(str(tmp_path))

    @pytest.mark.asyncio
    async def test_a_background_leftover_is_reaped(self, session, tmp_path):
        pidfile = tmp_path / "pid"
        result = await session.exec(f"sleep 60 & echo $! > {pidfile}; echo up")
        assert result.exit_code == 0
        assert "up" in result.stdout
        pid = int(pidfile.read_text().strip())
        if os.path.exists("/proc"):
            for _ in range(50):
                if not os.path.exists(f"/proc/{pid}"):
                    break
                await asyncio.sleep(0.02)
            assert not os.path.exists(f"/proc/{pid}")


class TestRespawn:
    @pytest.mark.asyncio
    async def test_exit_ends_the_shell_and_the_next_call_respawns(self, session):
        result = await session.exec("exit 3")
        assert result.exit_code == 3
        assert result.shell_died
        follow = await session.exec("printf back")
        assert follow.exit_code == 0
        assert follow.stdout == "back"

    @pytest.mark.asyncio
    async def test_timeout_kills_and_respawns(self, session):
        result = await session.exec("sleep 60", timeout=0.3)
        assert result.timed_out
        assert result.exit_code is None
        follow = await session.exec("printf alive")
        assert follow.stdout == "alive"

    @pytest.mark.asyncio
    async def test_cancel_kills_and_respawns(self, session):
        cancel = asyncio.Event()

        async def press() -> None:
            await asyncio.sleep(0.2)
            cancel.set()

        press_task = asyncio.create_task(press())
        result = await session.exec("sleep 60", cancel_event=cancel)
        await press_task
        assert result.cancelled
        follow = await session.exec("printf alive")
        assert follow.stdout == "alive"
