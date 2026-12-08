import random
import time
from collections import deque
from dataclasses import dataclass, field


class AdaptiveDelay:
    def __init__(self, base_delay=1.0, min_delay=1.0, max_delay=15.0, backoff_factor=2.0):
        self.current_delay = base_delay
        self.min_delay = min_delay
        self.max_delay = max_delay
        self.backoff_factor = backoff_factor

    def on_success(self):
        self.current_delay = max(self.min_delay, self.current_delay * 0.9)

    def on_error(self):
        self.current_delay = min(self.max_delay, self.current_delay * self.backoff_factor)

    def get_delay(self):
        return self.current_delay + random.uniform(-0.2, 0.4)


@dataclass
class RateMonitor:
    window_sec: float = 60.0
    timestamps: deque = field(default_factory=deque)

    def record(self):
        now = time.monotonic()
        self.timestamps.append(now)
        while self.timestamps and now - self.timestamps[0] > self.window_sec:
            self.timestamps.popleft()

    @property
    def rpm(self) -> int:
        return len(self.timestamps)