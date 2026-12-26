"""``ctx.models`` — the provider model-fetch registry."""

from __future__ import annotations

from ctx.plugins.plugin import plugin
from ctx.plugins.services import ModelFetchService


@plugin(name="models")
def apply(ctx, config):
    service = ModelFetchService()
    ctx.effect(service.reset)
    ctx.provide("models", service)


PLUGIN = apply
