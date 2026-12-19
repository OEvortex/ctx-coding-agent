import pytest
from ctx.core.permissions import _is_safe_bash_command


@pytest.mark.parametrize(
    "command",
    ["git -calias.x='!cmd' st", "git -c core.pager=sh diff", "git --config-env=a=b diff"],
)
def test_unsafe_git_config_commands(command: str) -> None:
    assert _is_safe_bash_command(command) is False


@pytest.mark.parametrize("command", ["git status", "git diff", "git -C /tmp status"])
def test_safe_git_commands(command: str) -> None:
    assert _is_safe_bash_command(command) is True
