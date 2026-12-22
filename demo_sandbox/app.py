from __future__ import annotations

import time


class PriceCalculator:
    def __init__(self, ttl_seconds: float = 5.0) -> None:
        self.ttl_seconds = ttl_seconds
        self._cache: dict[tuple[float, float], tuple[float, float]] = {}
        self.compute_calls: int = 0

    def calculate_total(self, base_price: float, tax_rate: float) -> float:
        if base_price < 0:
            raise ValueError('base_price must be non-negative')
        if tax_rate < 0:
            raise ValueError('tax_rate must be non-negative')

        key = (base_price, tax_rate)
        now = time.monotonic()
        cached = self._cache.get(key)
        if cached is not None:
            value, expires_at = cached
            if now < expires_at:
                return value

        self.compute_calls += 1
        result = round(base_price * (1.0 + tax_rate), 2)
        self._cache[key] = (result, now + self.ttl_seconds)
        return result
