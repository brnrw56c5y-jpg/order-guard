# order-guard

자동매매 봇의 주문 사고를 막는 안전장치 모음 — 단일 파일, 의존성 없음, MIT.

파이썬 자동매매 봇에서 가장 비싼 사고는 전략이 틀리는 게 아니라 **같은 주문이 두 번 나가거나, 타임아웃 뒤에 재시도해서 중복 체결되는 것**입니다. 이 모듈은 그 사고를 막는 부분만 모았습니다.

- **전략 코드가 아닙니다.** 종목 선정, 진입·청산 규칙, 시그널은 들어 있지 않습니다.
- **수익을 보장하지 않습니다.** 본인이 짠 매매 규칙을 실행하는 봇에 붙여 쓰는 개발 도구입니다.
- **네트워크·증권사 API를 호출하지 않습니다.** 순수 파이썬 표준 라이브러리만 씁니다.

## 들어 있는 것

| 구성 | 역할 |
| --- | --- |
| `IdempotencyGuard` | 같은 주문(종목·매수매도·수량·가격)이 TTL 안에 다시 제출되면 `DuplicateOrderError`로 차단합니다. |
| `safe_submit` | 주문을 **한 번만** 제출합니다. 타임아웃처럼 결과를 알 수 없으면 재시도 대신 `OrderOutcomeUnknownError`를 던집니다. 주문이 확실히 거절된 경우에만 가드를 풀어 재시도를 허용합니다. |
| `CircuitBreaker` | 연속 실패가 임계값에 닿으면 쿨다운 동안 주문을 멈춥니다(`CircuitOpenError`). 쿨다운이 끝나면 한 번 더 시도하고, 또 실패하면 바로 다시 열립니다. |
| `RetryPolicy` | 시세·잔고 조회 같은 **읽기 작업 전용** 지수 백오프. 지수 2배, 최대 지연 상한. |

주문 제출에는 재시도를 붙이지 않는 것이 이 모듈의 핵심 원칙입니다. 제출이 실패로 끝났을 때 그 실패가 "안 나갔다"는 뜻인지 "나갔는지 모른다"는 뜻인지 알 수 없기 때문입니다. 그래서 결과 불명은 재시도가 아니라 **증권사 주문조회로 확인**해야 하는 상태로 넘깁니다.

## 설치

복사 한 번이면 됩니다. pip 패키지로 배포하지 않습니다.

```bash
git clone https://github.com/brnrw56c5y-jpg/order-guard.git
cp order-guard/order_guard.py <내 봇 프로젝트>/
```

파이썬 3.8 이상에서 동작하며, 표준 라이브러리 외에 필요한 것이 없습니다.

## 사용법

```python
from order_guard import IdempotencyGuard, CircuitBreaker, safe_submit

guard = IdempotencyGuard(ttl_seconds=60)
breaker = CircuitBreaker(failure_threshold=3, cooldown_seconds=60)

def submit():
    return broker_api.order(symbol="005930", side="buy", qty=10, price=70000)

result = safe_submit(submit, guard, "005930", "buy", 10, 70000, breaker=breaker)
```

### 거절이 확정되는 예외를 구분하기

증권사 API가 "잔고 부족"처럼 **확실한 거절**을 예외로 알려준다면 `is_rejection`에 판정 함수를 넘기세요. 그때만 가드가 풀려 같은 주문을 다시 넣을 수 있습니다.

```python
safe_submit(
    submit, guard, "005930", "buy", 10, 70000,
    breaker=breaker,
    is_rejection=lambda e: isinstance(e, broker_api.InsufficientBalance),
)
```

`is_rejection`을 지정하지 않으면 **모든 예외를 결과 불명으로 취급**합니다. 모르면 막는 쪽이 안전한 기본값입니다.

### 결과 불명이 떴을 때

```python
try:
    safe_submit(submit, guard, "005930", "buy", 10, 70000, breaker=breaker)
except OrderOutcomeUnknownError:
    # 1) 자동 재시도 금지 — 같은 주문은 TTL 동안 가드에 잠겨 있습니다.
    # 2) 증권사 주문조회 API로 체결 여부를 확인합니다.
    # 3) 체결되지 않은 것이 확인되면 그때 처리 방향을 정합니다.
    ...
```

### 읽기 작업 재시도

```python
from order_guard import RetryPolicy

quotes = RetryPolicy(max_attempts=3, base_delay=1.0, max_delay=10.0).run(
    lambda: broker_api.quote("005930")
)
```

## 실행 예시와 테스트

```bash
python3 example.py                    # 실제 주문은 나가지 않는 데모
python3 -m unittest test_order_guard -v
```

데모는 가짜 증권사 함수만 씁니다. 테스트는 11개이며, 가짜 시계로 TTL·쿨다운 경계를 검증합니다.

```
Ran 11 tests in 0.001s

OK
```

## 어떤 경우를 막아주나

- 루프가 한 바퀴 더 돌아 같은 주문이 두 번 제출되는 경우
- 응답이 끊겨 재시도했더니 실제로는 두 번 체결되는 경우
- API 장애가 이어지는데 봇이 계속 주문을 던지는 경우

## 어떤 경우를 막아주지 않나

- 전략 자체의 손실, 시장 급변, 슬리피지
- 증권사 API의 사양 변경, 인증 만료
- 여러 프로세스가 동시에 도는 구조 — 가드는 프로세스 메모리에 있으므로, 다중 프로세스라면 공유 저장소(Redis 등) 기반으로 직접 바꿔야 합니다.
- 재시작 후 상태 유지 — 프로세스가 죽으면 가드 기록도 사라집니다.

## 스타터 킷 사전등록

증권사 API 연동, 중복주문 방지, 백테스트 구조, 모듈화된 실행 엔진까지 포함한 유료 스타터 킷을 준비 중입니다. 사전등록은 **결제가 아니며**, 관심 있다는 표시만 남기는 것입니다.

https://docs.google.com/forms/d/e/1FAIpQLSfx3HBYsAbj6JApBR-tqm7pMNwrWSf_YMZ-BotYbApORjyb8Q/viewform

이 저장소의 무료 모듈은 사전등록과 무관하게 그대로 쓰셔도 됩니다.

## 라이선스

MIT — `LICENSE` 참고.
