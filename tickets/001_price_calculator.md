# Ticket 001: PriceCalculator TTL Cache & Input Validation

- **Module:** `demo_sandbox/app.py`
- **Expected:** `PriceCalculator.calculate_total(base_price, tax_rate)` caches results for `ttl_seconds` using `time.monotonic()` and raises `ValueError` for negative inputs.
- **Actual:** Every call recomputes (`compute_calls` increments on duplicates), TTL is ignored, and negative values are accepted.
- **Acceptance Criteria:** All tests in `demo_sandbox/test_app.py` pass, structural linter passes, and adversarial reviewer approves.