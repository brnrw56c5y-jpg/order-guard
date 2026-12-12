"""주문 예외처리 가드 — 중복주문 방지, 서킷브레이커, 안전한 주문 제출.

전략 코드가 아닙니다. 본인의 매매 규칙을 구현한 봇에 붙여 쓰는
안전장치 모음이며, 수익을 보장하지 않습니다.

핵심 원칙:
- 같은 주문이 짧은 시간 안에 두 번 나가는 것을 막는다 (IdempotencyGuard).
- 주문 제출이 타임아웃 등으로 끝나면 "체결됐는지 모르는 상태"로 보고
  자동 재시도하지 않는다. 먼저 증권사 주문조회로 확인해야 한다.
- 연속 실패가 쌓이면 일정 시간 주문을 멈춘다 (CircuitBreaker).
- 조회 같은 읽기 작업의 재시도는 RetryPolicy의 백오프를 쓴다.
  주문 제출에는 재시도를 쓰지 않는다.
"""

from __future__ import annotations

import hashlib
import time
from typing import Callable, Hashable, Optional


class DuplicateOrderError(Exception):
    """TTL 안에 같은 주문이 이미 제출됐을 때."""


class CircuitOpenError(Exception):
    """연속 실패로 서킷브레이커가 열려 있을 때."""


class OrderOutcomeUnknownError(Exception):
    """주문 제출 결과를 알 수 없을 때 (타임아웃 등). 자동 재시도 금지."""


def order_fingerprint(symbol: str, side: str, quantity, price) -> str:
    raw = f"{symbol}|{side}|{quantity}|{price}".encode()
    return hashlib.sha256(raw).hexdigest()[:16]


class IdempotencyGuard:
    """같은 주문 지문이 TTL 안에 다시 들어오면 막는다."""

    def __init__(self, ttl_seconds: float = 60.0, clock: Callable[[], float] = time.monotonic):
        self.ttl = ttl_seconds
        self.clock = clock
        self._seen: dict[Hashable, float] = {}

    def check_and_record(self, symbol: str, side: str, quantity, price) -> str:
        key = order_fingerprint(symbol, side, quantity, price)
        now = self.clock()
        self._purge(now)
        if key in self._seen:
            raise DuplicateOrderError(
                f"중복 주문 차단: {symbol} {side} {quantity}주 @ {price} "
                f"(최근 {self.ttl:.0f}초 안에 같은 주문이 제출됐습니다)"
            )
        self._seen[key] = now
        return key

    def release(self, key: Hashable) -> None:
        """주문이 확실히 거절됐을 때만 호출해 재시도를 허용한다."""
        self._seen.pop(key, None)

    def _purge(self, now: float) -> None:
        expired = [k for k, t in self._seen.items() if now - t > self.ttl]
        for k in expired:
            del self._seen[k]


class CircuitBreaker:
    """연속 실패가 임계값에 닿으면 쿨다운 동안 주문을 멈춘다."""

    def __init__(self, failure_threshold: int = 3, cooldown_seconds: float = 60.0,
                 clock: Callable[[], float] = time.monotonic):
        self.threshold = failure_threshold
        self.cooldown = cooldown_seconds
        self.clock = clock
        self._failures = 0
        self._opened_at: Optional[float] = None

    def check(self) -> None:
        if self._opened_at is None:
            return
        if self.clock() - self._opened_at >= self.cooldown:
            # 쿨다운 종료: 다음 시도를 허용하되 실패 카운트는 유지해
            # 또 실패하면 바로 다시 열린다.
            self._opened_at = None
            return
        raise CircuitOpenError(
            f"연속 실패 {self._failures}회로 주문 중단 중 "
            f"(쿨다운 {self.cooldown:.0f}초)"
        )

    def record_success(self) -> None:
        self._failures = 0
        self._opened_at = None

    def record_failure(self) -> None:
        self._failures += 1
        if self._failures >= self.threshold:
            self._opened_at = self.clock()


class RetryPolicy:
    """읽기 작업(시세·잔고 조회 등) 재시도용 지수 백오프.

    주문 제출에는 쓰지 마세요. 제출 실패는 체결 여부를 먼저 확인해야 합니다.
    """

    def __init__(self, max_attempts: int = 3, base_delay: float = 1.0, max_delay: float = 30.0):
        self.max_attempts = max_attempts
        self.base_delay = base_delay
        self.max_delay = max_delay

    def delay_for(self, attempt: int) -> float:
        return min(self.base_delay * (2 ** attempt), self.max_delay)

    def run(self, fn: Callable, sleep: Callable[[float], None] = time.sleep):
        last_error = None
        for attempt in range(self.max_attempts):
            try:
                return fn()
            except Exception as e:  # noqa: BLE001 - 호출자가 예외 종류를 정한다
                last_error = e
                if attempt < self.max_attempts - 1:
                    sleep(self.delay_for(attempt))
        raise last_error


def safe_submit(submit: Callable, guard: IdempotencyGuard,
                symbol: str, side: str, quantity, price,
                breaker: Optional[CircuitBreaker] = None,
                is_rejection: Optional[Callable[[Exception], bool]] = None):
    """중복 방지 + 결과 불명 처리까지 포함해 주문을 한 번만 제출한다.

    - submit: 실제 증권사 API 주문 호출 (인자 없이 실행되는 함수)
    - is_rejection: 예외가 "주문이 확실히 거절됨"을 뜻하면 True를 반환하는 함수.
      거절이 확실할 때만 가드를 풀어 재시도를 허용한다.
      지정하지 않으면 모든 예외를 결과 불명으로 취급한다 (안전한 기본값).
    """
    if breaker is not None:
        breaker.check()
    key = guard.check_and_record(symbol, side, quantity, price)
    try:
        result = submit()
    except Exception as e:
        if is_rejection is not None and is_rejection(e):
            guard.release(key)
            if breaker is not None:
                breaker.record_failure()
            raise
        if breaker is not None:
            breaker.record_failure()
        raise OrderOutcomeUnknownError(
            f"주문 결과 불명: {symbol} {side} {quantity}주 @ {price}. "
            "자동 재시도하지 말고 증권사 주문조회로 체결 여부를 먼저 확인하세요."
        ) from e
    if breaker is not None:
        breaker.record_success()
    return result
