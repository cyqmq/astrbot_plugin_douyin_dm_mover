"""策略：去重、限流、重试决策（纯逻辑；时间由调用方传入，方便测试与复现）。"""

from __future__ import annotations

from .model import IncomingMessage, TargetRef


def is_forwardable(msg: IncomingMessage) -> bool:
    """补拉回来的历史消息只记录、不转发。"""
    return not msg.recovered


def dedupe_key(msg: IncomingMessage) -> str:
    """去重键：模型约定 msg.id = 会话 id + 原始消息 id。"""
    return str(msg.id)


def target_key(target: TargetRef) -> str:
    return f"{target.adapter_id}:{target.kind}:{target.target_id}"


def delivery_key(msg: IncomingMessage, target: TargetRef) -> str:
    """已发送记录的主键：同一条消息 × 同一个目标只发一次（重试、重启、重复投递都靠它）。"""
    return f"{dedupe_key(msg)}->{target_key(target)}"


def retry_delay(attempts_made: int, backoff: list[int]) -> float:
    """第 attempts_made 次失败后，下一次重试前要等多少秒（attempts_made 从 1 开始）。"""
    if not backoff:
        return 0.0
    idx = max(0, min(attempts_made - 1, len(backoff) - 1))
    return float(backoff[idx])


def should_retry(attempts_made: int, max_attempts: int, retryable: bool = True) -> bool:
    """已失败 attempts_made 次后是否还要重试。

    - 总尝试次数不超过 max_attempts；
    - retryable=False（配置错误、目标不存在这类再试也没用的失败）直接放弃，不浪费重试。
    """
    if not retryable:
        return False
    return attempts_made < max_attempts


class TokenBucket:
    """令牌桶：容量 = 每分钟上限，匀速回填。per_minute <= 0 表示不限。"""

    def __init__(self, per_minute: int = 0):
        self.per_minute = max(0, int(per_minute or 0))
        self.capacity = float(self.per_minute)
        self.tokens = self.capacity
        self.updated: float | None = None

    def _refill(self, now: float) -> None:
        if self.updated is None:
            self.updated = now
            return
        elapsed = max(0.0, now - self.updated)
        self.updated = now
        if self.per_minute > 0:
            self.tokens = min(self.capacity, self.tokens + elapsed * self.per_minute / 60.0)

    def wait_time(self, now: float, cost: float = 1.0) -> float:
        """0.0 = 现在就能发；否则返回还需要等多少秒。不扣令牌。"""
        if self.per_minute <= 0:
            return 0.0
        self._refill(now)
        if self.tokens >= cost:
            return 0.0
        return (cost - self.tokens) / (self.per_minute / 60.0)

    def consume(self, cost: float = 1.0) -> None:
        if self.per_minute > 0:
            self.tokens = max(0.0, self.tokens - cost)

    def reconfigure(self, per_minute: int, now: float) -> None:
        """热改速率：先按旧速率回填，再更新容量并把令牌数夹到新容量内。"""
        self._refill(now)
        self.per_minute = max(0, int(per_minute or 0))
        self.capacity = float(self.per_minute)
        self.tokens = min(self.tokens, self.capacity)

    def idle(self, now: float) -> bool:
        """桶是不是闲置了：没在限速，或者令牌已经回满（回满的桶和新建的桶一模一样，可以回收）。"""
        if self.per_minute <= 0:
            return True
        self._refill(now)
        return self.tokens >= self.capacity


class RateLimiter:
    """全局限流 + 每目标限流；两个桶都够才放行。

    设置改了不需要重建实例：调用 reconfigure(now) 热应用，已有目标桶按新速率继续。
    """

    def __init__(self, global_per_min: int = 0, per_target_per_min: int = 0):
        self.global_bucket = TokenBucket(global_per_min)
        self.per_target_per_min = max(0, int(per_target_per_min or 0))
        self.buckets: dict[str, TokenBucket] = {}

    def reconfigure(self, global_per_min: int, per_target_per_min: int, now: float) -> None:
        self.global_bucket.reconfigure(global_per_min, now)
        self.per_target_per_min = max(0, int(per_target_per_min or 0))
        for bucket in self.buckets.values():
            bucket.reconfigure(self.per_target_per_min, now)

    def forget_target(self, key: str) -> None:
        """目标被删除后释放它的桶，避免长期运行后字典无限增长。"""
        self.buckets.pop(key, None)

    def prune_idle(self, now: float) -> int:
        """回收闲置的目标桶（长期运行后目标桶不会无限增长），返回回收了几个。"""
        stale = [key for key, bucket in self.buckets.items() if bucket.idle(now)]
        for key in stale:
            self.buckets.pop(key, None)
        return len(stale)

    def _bucket(self, key: str) -> TokenBucket:
        bucket = self.buckets.get(key)
        if bucket is None:
            bucket = TokenBucket(self.per_target_per_min)
            self.buckets[key] = bucket
        return bucket

    def wait_time(self, key: str, now: float, cost: float = 1.0) -> float:
        """只看不扣：0.0 = 现在能发；否则返回还要等多少秒（用于先挑能发的任务，不浪费令牌）。"""
        return max(self.global_bucket.wait_time(now, cost), self._bucket(key).wait_time(now, cost))

    def consume(self, key: str, cost: float = 1.0) -> None:
        """真正发出后扣令牌（全局与目标各扣一份）。"""
        self.global_bucket.consume(cost)
        self._bucket(key).consume(cost)

    def try_take(self, key: str, now: float, cost: float = 1.0) -> float:
        """放行返回 0.0 并扣令牌；否则返回需要等待的秒数（不扣令牌）。"""
        wait = self.wait_time(key, now, cost)
        if wait > 0:
            return wait
        self.consume(key, cost)
        return 0.0
