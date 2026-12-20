"""Contract tests for `ctx.term.cache`: the paint generation and `Revisioned`."""

from __future__ import annotations

from ctx.term import cache


class TestGeneration:
    def test_bump_increments_by_one(self):
        before = cache.generation()
        cache.bump_generation()
        assert cache.generation() == before + 1

    def test_generation_is_monotonic(self):
        samples = [cache.generation()]
        for _ in range(3):
            cache.bump_generation()
            samples.append(cache.generation())
        assert samples == sorted(samples)
        assert len(set(samples)) == len(samples)

    def test_generation_is_an_int(self):
        assert isinstance(cache.generation(), int)


class TestRevisioned:
    def test_fresh_instance_starts_at_revision_zero(self):
        class Block(cache.Revisioned):
            pass

        assert Block().signature() == (0,)

    def test_assignment_bumps_the_revision(self):
        class Block(cache.Revisioned):
            pass

        block = Block()
        block.value = 1
        assert block.signature() == (1,)

    def test_same_object_assignment_does_not_bump(self):
        class Block(cache.Revisioned):
            pass

        shared = object()
        block = Block()
        block.value = shared
        revision = block.signature()
        block.value = shared
        assert block.signature() == revision

    def test_equal_but_not_identical_value_bumps(self):
        class Block(cache.Revisioned):
            pass

        block = Block()
        block.value = [1, 2]
        first = block.signature()
        # A new list that compares equal is still a new object a render could
        # read differently, so identity -- not equality -- decides.
        block.value = [1, 2]
        assert block.signature() != first

    def test_setting_rev_directly_does_not_recurse(self):
        class Block(cache.Revisioned):
            pass

        block = Block()
        block._rev = 7
        assert block.signature() == (7,)

    def test_revision_climbs_with_each_new_value(self):
        class Block(cache.Revisioned):
            pass

        block = Block()
        block.a = 1
        block.b = 2
        block.c = 3
        assert block.signature() == (3,)

    def test_signature_is_a_tuple(self):
        class Block(cache.Revisioned):
            pass

        assert isinstance(Block().signature(), tuple)

    def test_signature_can_be_overridden_to_add_fields(self):
        class Block(cache.Revisioned):
            def signature(self):
                return (*super().signature(), getattr(self, "extra", None))

        block = Block()
        block.extra = "x"
        assert block.signature() == (1, "x")
        block.extra = "x"  # same object -> no bump, same signature
        assert block.signature() == (1, "x")

    def test_instances_do_not_share_a_revision(self):
        class Block(cache.Revisioned):
            pass

        first, second = Block(), Block()
        first.value = 1
        assert first.signature() == (1,)
        assert second.signature() == (0,)
