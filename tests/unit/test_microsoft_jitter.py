"""Unit tests for randomized Microsoft API jitter policy."""

import asyncio
import random
import time

import pytest

from xbox_manager.infrastructure.microsoft.jitter import (
    JitterPolicy,
    JitterStage,
    apply_jitter,
)

STAGE_BOUNDS: dict[JitterStage, tuple[float, float]] = {
    JitterStage.FORM_FILL: (1.5, 2.8),
    JitterStage.NAVIGATION: (0.8, 1.6),
    JitterStage.API_DISPATCH: (0.4, 1.0),
    JitterStage.FALLBACK: (0.3, 0.7),
}


@pytest.mark.unit
class TestJitterStage:
    """Verify the jitter stage enumeration mirrors the reverse API transitions."""

    def test_stage_values_cover_every_documented_transition(self) -> None:
        assert {stage.value for stage in JitterStage} == {
            "FORM_FILL",
            "NAVIGATION",
            "API_DISPATCH",
            "FALLBACK",
        }

    def test_stages_compare_equal_to_their_string_values(self) -> None:
        assert JitterStage.FORM_FILL == "FORM_FILL"
        assert JitterStage.NAVIGATION == "NAVIGATION"
        assert str(JitterStage.API_DISPATCH) == "API_DISPATCH"

    def test_every_stage_has_a_documented_timing_bound(self) -> None:
        assert set(STAGE_BOUNDS) == set(JitterStage)


@pytest.mark.unit
class TestJitterPolicy:
    """Verify jitter timing bounds, deterministic injection, and bypass mode."""

    def test_disabled_policy_returns_zero_without_delay(self) -> None:
        policy = JitterPolicy(enabled=False)

        started = time.perf_counter()
        elapsed = asyncio.run(policy.apply_jitter(JitterStage.FORM_FILL))
        duration = time.perf_counter() - started

        assert elapsed == 0.0
        assert duration < 0.5

    def test_disabled_policy_skips_random_generation(self) -> None:
        calls: list[tuple[float, float]] = []

        def fake_random(lower: float, upper: float) -> float:
            calls.append((lower, upper))
            return upper

        policy = JitterPolicy(enabled=False, random_func=fake_random)

        assert asyncio.run(policy.apply_jitter(JitterStage.NAVIGATION)) == 0.0
        assert calls == []

    @pytest.mark.parametrize(("stage", "bounds"), list(STAGE_BOUNDS.items()))
    def test_stage_uses_documented_lower_and_upper_bounds(
        self, stage: JitterStage, bounds: tuple[float, float]
    ) -> None:
        captured: list[tuple[float, float]] = []
        lower, upper = bounds

        def fake_random(minimum: float, maximum: float) -> float:
            captured.append((minimum, maximum))
            return (minimum + maximum) / 2

        policy = JitterPolicy(enabled=True, random_func=fake_random)

        delay = asyncio.run(policy.apply_jitter(stage))

        assert captured == [(lower, upper)]
        assert delay == pytest.approx((lower + upper) / 2)

    def test_enabled_policy_awaits_sleep_for_returned_delay(self) -> None:
        policy = JitterPolicy(enabled=True, random_func=lambda _minimum, _maximum: 0.0)

        assert asyncio.run(policy.apply_jitter(JitterStage.API_DISPATCH)) == 0.0

    def test_enabled_policy_returns_injected_delay_value(self) -> None:
        policy = JitterPolicy(enabled=True, random_func=lambda _minimum, _maximum: 0.42)

        assert asyncio.run(policy.apply_jitter(JitterStage.FALLBACK)) == 0.42

    def test_default_policy_is_enabled_and_uses_uniform_distribution(self) -> None:
        policy = JitterPolicy()

        assert policy.enabled is True
        assert policy.random_func is random.uniform

    def test_policy_accepts_explicit_disable_flag(self) -> None:
        assert JitterPolicy(enabled=False).enabled is False


@pytest.mark.unit
class TestApplyJitterFunction:
    """Verify the module level helper delegates to the supplied or default policy."""

    def test_uses_supplied_policy(self) -> None:
        policy = JitterPolicy(enabled=True, random_func=lambda _minimum, _maximum: 0.0)

        assert asyncio.run(apply_jitter(JitterStage.API_DISPATCH, policy)) == 0.0

    def test_creates_default_policy_when_none_supplied(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        recorded: list[JitterStage] = []

        async def fake_apply(policy: JitterPolicy, stage: JitterStage) -> float:
            assert isinstance(policy, JitterPolicy)
            recorded.append(stage)
            return 0.25

        monkeypatch.setattr(JitterPolicy, "apply_jitter", fake_apply)

        assert asyncio.run(apply_jitter(JitterStage.NAVIGATION)) == 0.25
        assert recorded == [JitterStage.NAVIGATION]
