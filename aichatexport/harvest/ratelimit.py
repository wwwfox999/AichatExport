"""限速与退避（方案书 3.8）。"""

from __future__ import annotations

import random
import time
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class RateLimiter:
    """最小间隔 + 抖动。列表 1 req/s、详情 1-2 req/s 都在调用侧用不同实例表达。"""

    min_interval: float = 1.0
    jitter: float = 0.3
    sleep: Callable[[float], None] = time.sleep
    _last: float = field(default=0.0, init=False)

    def wait(self) -> float:
        now = time.monotonic()
        target = self._last + self.min_interval
        delay = max(0.0, target - now)
        if self.min_interval > 0:
            delay += random.uniform(0, self.min_interval * self.jitter)
        if delay > 0:
            self.sleep(delay)
        self._last = time.monotonic()
        return delay


class StopHarvest(RuntimeError):
    """达到退避上限或不可恢复状态，需要落盘断点并停机。"""


@dataclass
class Backoff:
    """403/429 → 30s → 2min → 10min，三次失败即停止。"""

    schedule: tuple[float, ...] = (30.0, 120.0, 600.0)
    sleep: Callable[[float], None] = time.sleep
    attempts: int = field(default=0, init=False)

    def next_delay(self) -> float:
        index = min(self.attempts, len(self.schedule) - 1)
        self.attempts += 1
        if self.attempts > len(self.schedule):
            raise StopHarvest("连续退避次数超限，已停止（进度已落盘）")
        return self.schedule[index]

    def reset(self) -> None:
        self.attempts = 0

    def wait(self) -> float:
        delay = self.next_delay()
        self.sleep(delay)
        return delay


def sleep_jitter(base: float, span: float = 0.6, sleep: Callable[[float], None] = time.sleep) -> None:
    sleep(base + random.uniform(0, span))
