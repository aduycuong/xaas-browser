"""Waits between retries: doubling, capped, with jitter so many agents do not come back at the same second."""

from __future__ import annotations

import random


def retry_delay(attempt: int, *, base: float = 1.0, cap: float = 60.0, rng: random.Random | None = None) -> float:
    """Seconds to wait before retry number `attempt` (0 for the first): full jitter over `min(cap, base * 2**attempt)`."""
    ceiling = min(cap, base * (2 ** max(0, attempt)))
    return (rng or random).uniform(ceiling / 2, ceiling)
