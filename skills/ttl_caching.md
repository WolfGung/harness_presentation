# Skill: In-Memory TTL Caching

When implementing TTL caching in Python:
- Use `time.monotonic()` to avoid wall-clock drift.
- Store `(value, expires_at)` tuples keyed by the immutable argument tuple.
- Increment computation counters only on cache miss or expired entry.