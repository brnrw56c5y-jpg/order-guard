"""order_guard 사용 예시 — 실제 주문은 나가지 않습니다."""

from order_guard import (
    CircuitBreaker,
    DuplicateOrderError,
    IdempotencyGuard,
    OrderOutcomeUnknownError,
    safe_submit,
)

guard = IdempotencyGuard(ttl_seconds=60)
breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=60)


def fake_broker_order():
    return {"order_id": "TEST-001", "status": "accepted"}


# 1) 정상 제출
print(safe_submit(fake_broker_order, guard, "005930", "buy", 10, 70000, breaker=breaker))

# 2) 같은 주문이 또 나가려 하면 차단
try:
    safe_submit(fake_broker_order, guard, "005930", "buy", 10, 70000, breaker=breaker)
except DuplicateOrderError as e:
    print("차단됨:", e)


# 3) 타임아웃이면 재시도하지 않고 결과 불명으로 처리
def timeout_order():
    raise TimeoutError("no response")


try:
    safe_submit(timeout_order, guard, "000660", "buy", 5, 180000, breaker=breaker)
except OrderOutcomeUnknownError as e:
    print("결과 불명:", e)
