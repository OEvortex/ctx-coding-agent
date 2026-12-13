"""DeepAI thinking levels.

The upstream catalog marks every model ``reasoning: true`` but never publishes
``reasoning_options``, so without a declared tier list ctx offered only
"default" and never sent ``reasoning_effort`` — the model always thought at its
own default depth and the picker had nothing to choose.
"""

from __future__ import annotations

from ctx.ai.dynamic_models import (
    CATALOG_SCHEMA_VERSION,
    DEEPAI_REASONING_EFFORTS,
    CachedCatalog,
    _normalize_deepai_models,
)
from ctx.ai.thinking import parse_models_dev_reasoning_options, resolve_reasoning_params


def _entry(**over):
    raw = {
        "id": "glm-5.3-flash",
        "contextWindow": 320000,
        "maxTokens": 131072,
        "reasoning": True,
        "theosPerRequest": "0",
        "input": ["text"],
    }
    raw.update(over)
    return raw


def test_a_reasoning_model_gets_the_effort_tiers():
    [entry] = _normalize_deepai_models([_entry()])
    assert entry["reasoning_options"] == [
        {"type": "effort", "values": list(DEEPAI_REASONING_EFFORTS)}
    ]
    level_map = parse_models_dev_reasoning_options(entry["reasoning_options"])
    assert level_map is not None
    assert level_map["off"] == "none"
    for level in ("low", "medium", "high", "xhigh", "max"):
        assert level_map[level] == level


def test_a_non_reasoning_model_gets_no_tiers():
    [entry] = _normalize_deepai_models([_entry(reasoning=False)])
    assert "reasoning_options" not in entry


def test_an_explicit_catalog_option_block_wins():
    declared = [{"type": "effort", "values": ["low", "high"]}]
    [entry] = _normalize_deepai_models([_entry(reasoning_options=declared)])
    assert entry["reasoning_options"] == declared


def test_levels_reach_the_wire_as_reasoning_effort():
    [entry] = _normalize_deepai_models([_entry()])
    level_map = parse_models_dev_reasoning_options(entry["reasoning_options"])
    assert level_map is not None
    for level in ("none", "low", "medium", "high", "xhigh", "max"):
        assert resolve_reasoning_params("openai-completions", level, level_map=level_map) == {
            "reasoning_effort": level
        }


def test_catalogs_written_by_an_older_schema_are_refetched():
    import pytest

    stale = {"provider": "deepai", "fetched_at": 0.0, "models": []}
    with pytest.raises(ValueError):
        CachedCatalog.from_dict(stale)
    fresh = {
        "provider": "deepai",
        "fetched_at": 0.0,
        "version": CATALOG_SCHEMA_VERSION,
        "models": [],
    }
    assert CachedCatalog.from_dict(fresh).provider == "deepai"
