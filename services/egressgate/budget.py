"""往外传了多少：一小时内超了就不让再传。

数字照 Muse 的实测笔记：60 分钟内，一个来源往一个域名超过 2 MiB，或所有来源加起来超过 5 MiB，就要重新审。
我们没有接审查模型，超了直接断开并记日志，等窗口过去。只算往外传的，下载不算。
"""
import threading
import time
from collections import deque

WINDOW_S = 3600
ONE_PAIR = 2 * 1024 * 1024
EVERYONE = 5 * 1024 * 1024


class Budget:
    def __init__(self, clock=time.monotonic):
        self._clock, self._lock = clock, threading.Lock()
        self._sent = deque()   # (时刻, 来源, 域名, 字节)

    def spend(self, source, host, size):
        """记一笔；还在预算里返回 True。超了的那一笔不记，也不许发出去。"""
        with self._lock:
            now = self._clock()
            while self._sent and self._sent[0][0] < now - WINDOW_S:
                self._sent.popleft()
            total = sum(n for *_, n in self._sent)
            pair = sum(n for _, s, h, n in self._sent if (s, h) == (source, host))
            if pair + size > ONE_PAIR or total + size > EVERYONE:
                return False
            last = self._sent[-1] if self._sent else None
            if last and last[1:3] == (source, host) and now - last[0] < 1:   # 同一秒的合成一笔，免得越记越长
                self._sent[-1] = (last[0], source, host, last[3] + size)
            else:
                self._sent.append((now, source, host, size))
            return True
