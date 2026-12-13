"""Permission modes: the vocabulary the UI switches between."""

from ctx.code.permissions import (
    BUILTIN_MODES,
    DEFAULT_MODE,
    PermissionMode,
    PermissionRuntime,
    mode_spec,
)


class TestModes:
    def test_default_is_auto(self):
        rt = PermissionRuntime()
        assert rt.mode == DEFAULT_MODE
        assert rt.permission_mode == PermissionMode.auto

    def test_set_mode_valid(self):
        rt = PermissionRuntime()
        assert rt.set_mode("ask")
        assert rt.mode == "ask"

    def test_set_mode_invalid(self):
        rt = PermissionRuntime()
        assert not rt.set_mode("bogus")
        assert rt.mode == "auto"

    def test_reset(self):
        rt = PermissionRuntime()
        rt.set_mode("auto")
        rt.reset()
        assert rt.mode == "ask"

    def test_mode_spec_lookups(self):
        spec = mode_spec("ask")
        assert spec is not None and spec.name == "Ask"
        assert mode_spec("nope") is None


class TestBuiltinModes:
    def test_two_modes(self):
        assert {m.id for m in BUILTIN_MODES} == {"ask", "auto"}
