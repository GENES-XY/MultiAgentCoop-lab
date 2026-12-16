"""Small, single-instance sliding windows, before credential checks or parsing bodies."""
from collections import deque
from math import ceil
from threading import Lock
import time

from .model import LimitExceeded


class RateLimiter:
    def __init__(self):
        self.lock = Lock()
        self.windows = {}

    def check(self, ip, path, write):
        if path in ("/api/login", "/api/register", "/api/github", "/api/github/callback"):
            group, cap = "auth", 12
        elif write:
            group, cap = "write", 30
        else:
            group, cap = "read", 180
        key = (ip, group)
        with self.lock:
            now = time.monotonic()
            if key not in self.windows and len(self.windows) >= 8192:
                self.windows = {k:q for k,q in self.windows.items() if q[-1] > now-60}
                if len(self.windows) >= 8192:
                    raise LimitExceeded("服务繁忙，请稍后再试。")
            hits = self.windows.setdefault(key, deque())
            while hits and hits[0] <= now-60:
                hits.popleft()
            if len(hits) >= cap:
                raise LimitExceeded("访问过于频繁，请稍后再试。", ceil(hits[0]+60-now))
            hits.append(now)
