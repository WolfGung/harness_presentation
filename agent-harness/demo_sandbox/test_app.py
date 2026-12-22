from __future__ import annotations

import time
import pytest

from app import PriceCalculator


def test_calculate_total_uses_cache() -> None:
    calc = PriceCalculator(ttl_seconds=2.0)
    first = calc.calculate_total(100.0, 0.2)
    second = calc.calculate_total(100.0, 0.2)

    assert first == 120.0
    assert second == 120.0
    assert calc.compute_calls == 1


def test_cache_expires_after_ttl() -> None:
    calc = PriceCalculator(ttl_seconds=0.15)
    calc.calculate_total(50.0, 0.1)
    assert calc.compute_calls == 1

    time.sleep(0.2)
    calc.calculate_total(50.0, 0.1)
    assert calc.compute_calls == 2


def test_negative_inputs_raise_value_error() -> None:
    calc = PriceCalculator()
    with pytest.raises(ValueError):
        calc.calculate_total(-10.0, 0.2)
    with pytest.raises(ValueError):
        calc.calculate_total(10.0, -0.1)
