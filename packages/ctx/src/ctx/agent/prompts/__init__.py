"""System prompt package for Ctx — assembly mechanism only.

Public surface: :func:`build_system_prompt` composes the base identity plus
whatever sections are registered in :mod:`ctx.agent.prompts.registry`. The
persona and product-specific content live in the product package
(``ctx.code.prompts``), not here.

:mod:`ctx.agent.prompts.model` answers the model-shaped questions a product
needs to render that content: which family the model belongs to, whether it
gets the LITE tier, and which overlay text applies to it.
"""

from .builder import build_system_prompt
from .env import ENV_HEADER, build_env_section
from .model import (
    FAMILY_ANTHROPIC,
    FAMILY_GOOGLE,
    FAMILY_OPENAI,
    FAMILY_OTHER,
    LITE_CONTEXT_CEILING,
    LITE_NAME_TOKENS,
    OVERLAY_HEADER,
    TIER_FULL,
    TIER_LITE,
    build_model_overlay_section,
    lite_models,
    model_family,
    model_overlay,
    register_model_overlay,
    select_prompt_tier,
    set_lite_models,
    unregister_model_overlay,
)
from .registry import (
    PromptEnv,
    PromptSection,
    base_prompt,
    prompt_sections,
    register_base_prompt,
    register_prompt_section,
    unregister_prompt_section,
)
from .tooling import TOOL_USAGE_HEADER, build_tool_guidelines_section

__all__ = [
    "ENV_HEADER",
    "FAMILY_ANTHROPIC",
    "FAMILY_GOOGLE",
    "FAMILY_OPENAI",
    "FAMILY_OTHER",
    "LITE_CONTEXT_CEILING",
    "LITE_NAME_TOKENS",
    "OVERLAY_HEADER",
    "TIER_FULL",
    "TIER_LITE",
    "TOOL_USAGE_HEADER",
    "PromptEnv",
    "PromptSection",
    "base_prompt",
    "build_env_section",
    "build_model_overlay_section",
    "build_system_prompt",
    "build_tool_guidelines_section",
    "lite_models",
    "model_family",
    "model_overlay",
    "prompt_sections",
    "register_base_prompt",
    "register_model_overlay",
    "register_prompt_section",
    "select_prompt_tier",
    "set_lite_models",
    "unregister_model_overlay",
    "unregister_prompt_section",
]
