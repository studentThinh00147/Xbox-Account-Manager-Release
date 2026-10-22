"""Configurable randomized pauses between Microsoft API stages."""

import asyncio
import random
from collections.abc import Callable
from enum import StrEnum


class JitterStage(StrEnum):
    FORM_FILL = "FORM_FILL"
    NAVIGATION = "NAVIGATION"
    API_DISPATCH = "API_DISPATCH"
    FALLBACK = "FALLBACK"


class JitterPolicy:
    def __init__(
        self, enabled: bool = True, random_func: Callable[[float, float], float] = random.uniform
    ) -> None:
        self.enabled = enabled
        self.random_func = random_func

    async def apply_jitter(self, stage: JitterStage) -> float:
        bounds = {
            JitterStage.FORM_FILL: (1.5, 2.8),
            JitterStage.NAVIGATION: (0.8, 1.6),
            JitterStage.API_DISPATCH: (0.4, 1.0),
            JitterStage.FALLBACK: (0.3, 0.7),
        }
        if not self.enabled:
            return 0.0
        lower, upper = bounds[stage]
        delay = self.random_func(lower, upper)
        await asyncio.sleep(delay)
        return delay


async def apply_jitter(stage: JitterStage, policy: JitterPolicy | None = None) -> float:
    return await (policy or JitterPolicy()).apply_jitter(stage)
