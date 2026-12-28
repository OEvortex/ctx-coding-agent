"""The persisted config schema: one model per section, and their defaults."""

from __future__ import annotations

from copy import deepcopy
from importlib import resources
from typing import Any, Literal, get_args

import yaml
from pydantic import BaseModel, Field, model_validator

from ctx.core.paths import CONFIG_DIR_NAME  # noqa: F401 - re-exported by ctx.core.config

OnOverflowMode = Literal["continue", "pause"]
AuthMode = Literal["auto", "required", "none"]
PermissionMode = Literal["prompt", "auto"]
NotificationMode = Literal["on", "off"]
PERMISSION_MODES: tuple[PermissionMode, ...] = get_args(PermissionMode)
NOTIFICATION_MODES: tuple[NotificationMode, ...] = get_args(NotificationMode)


def _load_default_config_yaml() -> dict[str, Any]:

    content = (
        resources.files("ctx.core.defaults").joinpath("config.yml").read_text(encoding="utf-8")
    )
    return yaml.safe_load(content) or {}


_DEFAULT_CONFIG_DATA = _load_default_config_yaml()
CURRENT_CONFIG_VERSION = int(_DEFAULT_CONFIG_DATA.get("meta", {}).get("config_version", 13))


class MetaConfig(BaseModel):
    config_version: int = CURRENT_CONFIG_VERSION


ThinkingLinesOption = Literal["1", "2", "3", "4", "5", "none"]
THINKING_LINES_OPTIONS: tuple[ThinkingLinesOption, ...] = get_args(ThinkingLinesOption)


class UIConfig(BaseModel):
    # When true, finalized thinking blocks are collapsed to a single line summary.
    # Set to false to always show the full thinking content.
    collapse_thinking: bool = True
    # Number of lines to show when thinking is collapsed. "none" means no truncation.
    thinking_lines: ThinkingLinesOption = "1"
    # When true, tool icon and name use badge label color on success.
    colored_tool_badge: bool = True
    # Show the list of keyboard shortcuts in the welcome section on launch.
    # Set to false to hide the shortcuts panel.
    show_welcome_shortcuts: bool = True
    # Models hidden from the /model picker. Use a provider name ("github-copilot")
    # to hide all its models, or "provider:model" to hide a specific model.
    # Hidden models remain usable via config defaults or session resume.
    hidden_models: list[str] = []
    # When true, each burst of thoughts/tools is summarized in its own row
    # before the commentary block that follows it.
    merged_turn_summary: bool = True
    # When true, thoughts and tools are collapsed after a turn completes.
    collapse_after_turn: bool = True
    # Provider slug whose models appear in the /model picker. Empty (default)
    # shows every provider; a non-empty slug restricts the picker to that one
    # provider. Pick via the /provider dropdown (or set directly).
    model_provider_filter: str = ""
    # When true, replies may include fenced ```genui blocks that render as
    # interactive terminal UIs (see ctx.term.genui). Off by default.
    genui: bool = False


class SystemPromptConfig(BaseModel):
    git_context: bool = False
    todo_context: bool = False
    #: ``full`` is the one prompt every model gets. ``lite`` opts into the
    #: shorter body; it is never selected from the model id.
    prompt_tier: Literal["full", "lite"] = "full"


class AuthConfig(BaseModel):
    openai_compat: AuthMode = "auto"
    anthropic_compat: AuthMode = "auto"


class TLSConfig(BaseModel):
    insecure_skip_verify: bool = False


class LLMConfig(BaseModel):
    default_provider: str
    default_model: str
    default_base_url: str = ""
    default_thinking_level: str
    system_prompt: SystemPromptConfig
    tool_call_idle_timeout_seconds: float = 180
    request_timeout_seconds: float = 600
    auth: AuthConfig = AuthConfig()
    tls: TLSConfig = TLSConfig()


class CompactionConfig(BaseModel):
    on_overflow: OnOverflowMode = "continue"
    threshold_percent: float = 80.0
    #: Output budget for the summary request (openclaude reserves 20k).
    summary_max_tokens: int = 20_000
    #: Recent messages preserved verbatim after the summary.
    keep_recent_tokens: int = 12_000
    keep_max_tokens: int = 40_000
    min_text_messages: int = 5
    prune_tool_results: bool = True
    tool_results_to_keep: int = 3


class AgentConfig(BaseModel):
    max_turns: int = 500
    default_context_window: int = 200000


class PermissionsConfig(BaseModel):
    mode: PermissionMode = "prompt"


class NotificationsConfig(BaseModel):
    enabled: bool = False
    volume: float = Field(default=0.5, ge=0.0, le=1.0)


class RecapConfig(BaseModel):
    """Automatic idle session recap (drafted by the current model)."""

    enabled: bool = True
    idle_seconds: float = Field(default=60, ge=5)


class SessionRetentionConfig(BaseModel):
    """Automatic cleanup of old session logs.

    Token usage is folded into the ledger in ``ctx.db`` before a session is removed,
    so pruning never costs you the lifetime figures ``/usage`` reports.
    """

    enabled: bool = True
    #: Untouched for longer than this before a file is eligible. ``0`` disables
    #: the age gate, leaving only the ``keep_recent`` floor.
    max_age_days: int = Field(default=90, ge=0)
    #: The newest N sessions per project directory always survive.
    keep_recent: int = Field(default=20, ge=0)


class LastSelectedConfig(BaseModel):
    model_id: str | None = None
    provider: str | None = None
    thinking_level: str | None = None
    agent: str | None = None


class RecentModelsEntry(BaseModel):
    provider: str
    model_id: str


class RecentModelsConfig(BaseModel):
    entries: list[RecentModelsEntry] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def _drop_invalid_entries(cls, data: Any) -> Any:
        # Tolerate corrupt entries (e.g. model_id: null) that older writes
        # or manual edits may have produced, instead of failing config load.
        if isinstance(data, dict) and isinstance(data.get("entries"), list):
            data = {
                **data,
                "entries": [
                    e for e in data["entries"] if isinstance(e, dict) and e.get("model_id")
                ],
            }
        return data


class AgentsConfig(BaseModel):
    """Switchable handoff agents configuration.

    ``default`` is the name of the agent to activate at session start when
    no ``--agent`` flag is passed and ``CTX_AGENT`` is unset. Empty string
    (default) means "no agent active".

    ``switch_mode`` controls how Shift+Tab / ``/agent <name>`` behaves:

    * ``"lock"`` (default): the active agent is set at session start;
      switching via the TUI/CLI starts a new session JSONL preserving
      lineage. Cheap and predictable.
    * ``"hot"``: switching re-renders the system prompt + tools in place
      on the next turn. Experimental; the model may see a discontinuity.
    """

    default: str = ""
    switch_mode: str = "lock"  # "lock" | "hot"
    # Extra agent-file paths (project-local or global). Files in
    # ``<cwd>/.ctx/agent/`` and ``~/.ctx/agent/`` are always discovered.
    files: list[str] = Field(default_factory=list)


class ToolExecConfig(BaseModel):
    """How the turn runner executes a batch of tool calls.

    ``parallel`` lets independent, side-effect-free reads (``read``, ``grep``,
    ``find``, ``web``) run concurrently instead of one after another. Mutating,
    interactive, and shared-state tools stay serial and ordered. ``max_parallel``
    caps the batch width so a wide fan-out does not open dozens of file handles at
    once. The model still waits for the entire batch before its next turn.
    """

    parallel: bool = True
    max_parallel: int = Field(default=8, ge=1)


class ExperimentalConfig(BaseModel):
    """Opt-in features that are still settling.

    ``snapshots`` captures the workspace into ctx's private snapshot store
    after each model turn and enables ``/undo`` and ``/redo``. Off by default
    because the store takes disk space under ``~/.ctx/snapshots``.
    """

    snapshots: bool = False


class ConfigSchema(BaseModel):
    meta: MetaConfig
    llm: LLMConfig
    ui: UIConfig
    compaction: CompactionConfig
    agent: AgentConfig
    permissions: PermissionsConfig
    notifications: NotificationsConfig = NotificationsConfig()
    recap: RecapConfig = RecapConfig()
    session_retention: SessionRetentionConfig = SessionRetentionConfig()
    last_selected: LastSelectedConfig = LastSelectedConfig()
    recent_models: RecentModelsConfig = RecentModelsConfig()
    # Switchable handoff agents (``.ctx/agent/<name>.py``).
    agents: AgentsConfig = AgentsConfig()
    # Parallel execution of independent read-only tool calls in one turn.
    tools: ToolExecConfig = ToolExecConfig()
    # Opt-in features that are still settling.
    experimental: ExperimentalConfig = ExperimentalConfig()


# =================================================================================================
# Runtime Config Accessors
# =================================================================================================


class _BinariesConfig:
    def __init__(self, binaries: set[str]) -> None:
        self._binaries = binaries

    def has(self, binary: str) -> bool:
        return binary in self._binaries

    @property
    def rg(self) -> bool:
        return "rg" in self._binaries

    @property
    def fd(self) -> bool:
        return "fd" in self._binaries

    @property
    def gh(self) -> bool:
        return "gh" in self._binaries


class Config:
    def __init__(self, data: dict[str, Any]) -> None:
        merged = self.merge_with_defaults(data)
        self._parsed = ConfigSchema.model_validate(merged)

    @staticmethod
    def deep_merge(base: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
        merged = deepcopy(base)
        for key, value in overrides.items():
            current_value = merged.get(key)
            if isinstance(current_value, dict) and isinstance(value, dict):
                merged[key] = Config.deep_merge(current_value, value)
            else:
                merged[key] = deepcopy(value)
        return merged

    @staticmethod
    def _apply_legacy_key_shims(data: dict[str, Any]) -> dict[str, Any]:
        normalized_data = deepcopy(data)

        llm = normalized_data.get("llm")
        if isinstance(llm, dict):
            legacy_prompt = llm.get("system_prompt")
            if isinstance(legacy_prompt, str):
                llm["system_prompt"] = {}

            legacy_git_context = llm.pop("system_prompt_git_context", None)
            if isinstance(legacy_git_context, bool):
                system_prompt = llm.get("system_prompt")
                if not isinstance(system_prompt, dict):
                    system_prompt = {}
                    llm["system_prompt"] = system_prompt
                system_prompt.setdefault("git_context", legacy_git_context)

        return normalized_data

    @staticmethod
    def merge_with_defaults(data: dict[str, Any]) -> dict[str, Any]:
        normalized_data = Config._apply_legacy_key_shims(data)
        return Config.deep_merge(_DEFAULT_CONFIG_DATA, normalized_data)

    @property
    def llm(self) -> LLMConfig:
        return self._parsed.llm

    @property
    def ui(self) -> UIConfig:
        return self._parsed.ui

    @property
    def compaction(self) -> CompactionConfig:
        return self._parsed.compaction

    @property
    def agent(self) -> AgentConfig:
        return self._parsed.agent

    @property
    def permissions(self) -> PermissionsConfig:
        return self._parsed.permissions

    @property
    def notifications(self) -> NotificationsConfig:
        return self._parsed.notifications

    @property
    def recap(self) -> RecapConfig:
        return self._parsed.recap

    @property
    def session_retention(self) -> SessionRetentionConfig:
        return self._parsed.session_retention

    @property
    def binaries(self) -> _BinariesConfig:
        from .capabilities import AVAILABLE_BINARIES

        return _BinariesConfig(AVAILABLE_BINARIES)

    @property
    def agents(self) -> AgentsConfig:
        return self._parsed.agents

    @property
    def tools(self) -> ToolExecConfig:
        return self._parsed.tools

    @property
    def experimental(self) -> ExperimentalConfig:
        return self._parsed.experimental
