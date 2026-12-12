import unittest

from order_guard import (
    CircuitBreaker,
    CircuitOpenError,
    DuplicateOrderError,
    IdempotencyGuard,
    OrderOutcomeUnknownError,
    RetryPolicy,
    safe_submit,
)


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class TestIdempotencyGuard(unittest.TestCase):
    def test_same_order_within_ttl_is_blocked(self):
        clock = FakeClock()
        guard = IdempotencyGuard(ttl_seconds=60, clock=clock)
        guard.check_and_record("005930", "buy", 10, 70000)
        with self.assertRaises(DuplicateOrderError):
            guard.check_and_record("005930", "buy", 10, 70000)

    def test_same_order_after_ttl_is_allowed(self):
        clock = FakeClock()
        guard = IdempotencyGuard(ttl_seconds=60, clock=clock)
        guard.check_and_record("005930", "buy", 10, 70000)
        clock.now = 61
        guard.check_and_record("005930", "buy", 10, 70000)  # no raise

    def test_different_quantity_is_allowed(self):
        guard = IdempotencyGuard(ttl_seconds=60, clock=FakeClock())
        guard.check_and_record("005930", "buy", 10, 70000)
        guard.check_and_record("005930", "buy", 5, 70000)  # no raise

    def test_release_allows_retry_after_rejection(self):
        guard = IdempotencyGuard(ttl_seconds=60, clock=FakeClock())
        key = guard.check_and_record("005930", "buy", 10, 70000)
        guard.release(key)
        guard.check_and_record("005930", "buy", 10, 70000)  # no raise


class TestCircuitBreaker(unittest.TestCase):
    def test_opens_after_consecutive_failures(self):
        clock = FakeClock()
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=30, clock=clock)
        for _ in range(3):
            breaker.record_failure()
        with self.assertRaises(CircuitOpenError):
            breaker.check()

    def test_success_resets_failure_count(self):
        breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=30, clock=FakeClock())
        breaker.record_failure()
        breaker.record_failure()
        breaker.record_success()
        breaker.record_failure()
        breaker.record_failure()
        breaker.check()  # still closed

    def test_half_open_after_cooldown(self):
        clock = FakeClock()
        breaker = CircuitBreaker(failure_threshold=1, cooldown_seconds=30, clock=clock)
        breaker.record_failure()
        clock.now = 31
        breaker.check()  # no raise after cooldown


class TestRetryPolicy(unittest.TestCase):
    def test_backoff_doubles_and_caps(self):
        policy = RetryPolicy(max_attempts=4, base_delay=1.0, max_delay=5.0)
        self.assertEqual([policy.delay_for(i) for i in range(4)], [1.0, 2.0, 4.0, 5.0])


class TestSafeSubmit(unittest.TestCase):
    def test_success_returns_result_and_records(self):
        guard = IdempotencyGuard(ttl_seconds=60, clock=FakeClock())
        result = safe_submit(lambda: {"order_id": "A1"}, guard, "005930", "buy", 10, 70000)
        self.assertEqual(result, {"order_id": "A1"})
        with self.assertRaises(DuplicateOrderError):
            safe_submit(lambda: {"order_id": "A2"}, guard, "005930", "buy", 10, 70000)

    def test_rejection_releases_guard(self):
        guard = IdempotencyGuard(ttl_seconds=60, clock=FakeClock())

        def reject():
            raise ValueError("insufficient balance")

        with self.assertRaises(ValueError):
            safe_submit(reject, guard, "005930", "buy", 10, 70000,
                        is_rejection=lambda e: isinstance(e, ValueError))
        # 같은 주문 재시도 가능해야 한다
        result = safe_submit(lambda: {"order_id": "A1"}, guard, "005930", "buy", 10, 70000)
        self.assertEqual(result["order_id"], "A1")

    def test_unknown_outcome_keeps_guard_locked(self):
        guard = IdempotencyGuard(ttl_seconds=60, clock=FakeClock())

        def timeout():
            raise TimeoutError("no response")

        with self.assertRaises(OrderOutcomeUnknownError):
            safe_submit(timeout, guard, "005930", "buy", 10, 70000)
        # 체결 여부 확인 전에는 같은 주문을 다시 넣을 수 없어야 한다
        with self.assertRaises(DuplicateOrderError):
            safe_submit(lambda: {"order_id": "A2"}, guard, "005930", "buy", 10, 70000)


if __name__ == "__main__":
    unittest.main()
