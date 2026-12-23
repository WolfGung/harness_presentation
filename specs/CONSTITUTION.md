# Engineering Constitution (Binding Rules)

1. **Input Validation:** Public calculation methods must validate inputs and raise explicit `ValueError` on negative numbers.
2. **Deterministic Time:** TTL and expiration logic must use `time.monotonic()`, never `time.time()`.
3. **No Bare Except:** Never use bare `except:` blocks.
4. **Type Annotations:** All public methods and `__init__` must have Python type annotations.
5. **Small Files:** Keep implementation modules under 150 lines so context stays clean for agents.