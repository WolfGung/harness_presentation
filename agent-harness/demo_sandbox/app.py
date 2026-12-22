from __future__ import annotations


class PriceCalculator:
    def __init__(self, ttl_seconds: float = 5.0) -> None:
        self.ttl_seconds = ttl_seconds
        self.compute_calls: int = 0

    def calculate_total(self, base_price: float, tax_rate: float) -> float:
        self.compute_calls += 1
        return round(base_price * (1.0 + tax_rate), 2)