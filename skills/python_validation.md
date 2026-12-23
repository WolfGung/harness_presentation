# Skill: Python Input Validation

When adding validation to numeric calculation methods:
- Check preconditions at the very top of the method before cache lookup.
- Raise `ValueError` with a clear message naming the invalid parameter (e.g., `base_price must be non-negative`).
- Do not silently clamp or coerce negative numbers to zero.