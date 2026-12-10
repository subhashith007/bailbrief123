"""Small in-process rate limiting, Groq budget and response caching.

The app runs as a single gunicorn worker, so in-memory state is enough. Each
structure is bounded so memory stays flat on Render's 512 MB plan.
"""

from collections import OrderedDict, deque
import hashlib
import json
import os
from threading import Lock
from time import monotonic, time


class RateLimiter:
    """Sliding-window limits per key (a visitor IP), per minute and per day."""

    def __init__(self, per_minute: int, per_day: int, max_keys: int = 5000, clock=monotonic):
        self.per_minute, self.per_day = per_minute, per_day
        self.max_keys = max_keys
        self.clock = clock
        self._hits: OrderedDict[str, deque] = OrderedDict()
        self._lock = Lock()

    def check(self, key: str) -> tuple[bool, float]:
        """Record a hit and return (allowed, seconds_until_retry)."""
        if self.per_minute <= 0 and self.per_day <= 0:
            return True, 0.0
        now = self.clock()
        with self._lock:
            hits = self._hits.pop(key, None) or deque()
            while hits and now - hits[0] >= 86400:
                hits.popleft()
            recent = sum(1 for stamp in hits if now - stamp < 60)
            retry = 0.0
            if self.per_minute > 0 and recent >= self.per_minute:
                oldest_recent = next(stamp for stamp in hits if now - stamp < 60)
                retry = 60 - (now - oldest_recent)
            elif self.per_day > 0 and len(hits) >= self.per_day:
                retry = 86400 - (now - hits[0])
            else:
                hits.append(now)
            self._hits[key] = hits
            while len(self._hits) > self.max_keys:
                self._hits.popitem(last=False)
            return retry == 0.0, retry


class GroqBudget:
    """Global cap on outgoing Groq calls so a traffic spike cannot run up cost."""

    def __init__(self, per_minute: int, per_day: int, clock=monotonic):
        self.limiter = RateLimiter(per_minute, per_day, max_keys=1, clock=clock)

    @classmethod
    def from_env(cls) -> "GroqBudget":
        return cls(
            int(os.environ.get("BAILBRIEF_GROQ_CALLS_PER_MINUTE", "25")),
            int(os.environ.get("BAILBRIEF_GROQ_CALLS_PER_DAY", "1500")),
        )

    def take(self) -> bool:
        return self.limiter.check("groq")[0]


class TTLCache:
    """A bounded least-recently-used cache whose entries expire."""

    def __init__(self, max_items: int = 512, ttl_seconds: float = 6 * 3600, clock=time):
        self.max_items, self.ttl, self.clock = max_items, ttl_seconds, clock
        self._items: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._lock = Lock()
        self.hits = self.misses = 0

    @staticmethod
    def key(*parts) -> str:
        raw = json.dumps(parts, ensure_ascii=False, sort_keys=True, default=str)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, key: str):
        with self._lock:
            item = self._items.get(key)
            if item is None or self.clock() - item[0] > self.ttl:
                self._items.pop(key, None)
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return item[1]

    def set(self, key: str, value) -> None:
        if self.max_items <= 0:
            return
        with self._lock:
            self._items[key] = (self.clock(), value)
            self._items.move_to_end(key)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)

    def __len__(self) -> int:
        return len(self._items)
