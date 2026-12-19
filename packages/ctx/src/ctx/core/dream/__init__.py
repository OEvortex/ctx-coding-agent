"""Session consolidation behind ``/dream``.

The package is split by responsibility:

* :mod:`.redaction` -- secret redaction and the shared budget constants.
* :mod:`.surfaces` -- the editable harness surfaces and their path rules.
* :mod:`.trees` -- reading, validating and writing a harness tree.
* :mod:`.digests` -- digesting recent sessions for the model.
* :mod:`.state` -- per-repository state and the consolidation prompt.
* :mod:`.proposals` -- parsing, validating and formatting the model's plan.
"""

from __future__ import annotations

from ctx.core.paths import get_config_dir

from .digests import (
    SessionDigest,
    combine_digests,
    digest_session,
    load_state,
    mark_completed,
    repo_key,
    reset_state,
    scan_sessions,
)
from .proposals import (
    DreamError,
    Proposal,
    Validation,
    apply_and_validate,
    build_user_message,
    format_plan,
    generate_dream,
    parse_proposal,
)
from .redaction import ALWAYS_ON_MAX_CHARS, DREAM_MAX_TOKENS, redact_secrets
from .state import DREAM_SYSTEM_PROMPT  # noqa: F401  (the consolidation prompt)
from .surfaces import (
    Surface,
    global_surface,
    is_allowed_on_surface,
    list_skill_names,
    normalize_rel,
    project_surface,
    read_harness_tree,
    skill_metadata,
    validate_tree,
)
from .trees import FileChange, save_harness_changes, tree_changes

__all__ = [
    "ALWAYS_ON_MAX_CHARS",
    "DREAM_MAX_TOKENS",
    "DreamError",
    "FileChange",
    "Proposal",
    "SessionDigest",
    "Surface",
    "Validation",
    "apply_and_validate",
    "build_user_message",
    "combine_digests",
    "digest_session",
    "format_plan",
    "generate_dream",
    "get_config_dir",
    "global_surface",
    "is_allowed_on_surface",
    "list_skill_names",
    "load_state",
    "mark_completed",
    "normalize_rel",
    "parse_proposal",
    "project_surface",
    "read_harness_tree",
    "redact_secrets",
    "repo_key",
    "reset_state",
    "save_harness_changes",
    "scan_sessions",
    "skill_metadata",
    "tree_changes",
    "validate_tree",
]
