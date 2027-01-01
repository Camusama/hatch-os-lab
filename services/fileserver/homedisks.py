"""家目录那块盘归哪台机器用：一块盘同一时刻只许挂在一台机器上。

盘是 JuiceFS 的，文件切成块存在 R2 的 <盘名>/ 下面，机器里干活的是 services/homedisk/home_disk.py。这里只管三件事：
谁拿着它、它到了第几代、给那台机器一份只能碰这块盘、到点作废的凭证。
换一台机器就进一代，只从最新的一版元数据接着写；旧机器万一又活过来，写的是旧一代，不会有人再读。

  GET  /disk                       {volume, machine, generation, host}，host 是机器要放行的 R2 域名
  POST /claim {machine, force}     归这台用。已经是它的，还是原来那一代；别的机器拿着就拒绝，
                                   调用方查实那台没了，才许带 force 再来
  POST /attached {generation}      挂好了，第一版元数据已经在 R2：只留最近三代，旧的每代只留最后一版
  POST /renew {machine}            换一份没过期的凭证
"""
import json
import os
import threading
import urllib.parse

from objectfiles import Objects
from rules import refuse

CREDENTIAL_S = 24 * 3600   # 比 JuiceFS 回收站的两天短：失联的旧机器删不到新机器还要用的块


class HomeDisk:
    def __init__(self, records: Objects, disk: Objects, credential):
        """records：登记放在哪，机器的凭证碰不到那里。credential(前缀, 几秒) → 临时凭证。"""
        self.records, self.disk, self.credential = records, disk, credential
        self.volume = disk.prefix.rstrip("/")
        self.lock = threading.Lock()

    def _load(self) -> dict:
        got = self.records.open(f"{self.volume}.json")
        return json.loads(got["Body"].read()) if got else {"machine": "", "generation": 0, "used": False}

    def _save(self, now: dict) -> None:
        self.records.put(f"{self.volume}.json", json.dumps(now).encode(), ContentType="application/json")

    def _checkpoints(self) -> list[str]:
        """一版一版的元数据，旧的在前。"""
        return sorted(o["name"] for o in self.disk.under("checkpoints/")[0])

    def _key(self) -> dict:
        return self.credential(self.disk.prefix, CREDENTIAL_S)

    def look(self) -> dict:
        now = self._load()
        return {"volume": self.volume, "machine": now["machine"], "generation": now["generation"],
                "host": urllib.parse.urlparse(os.environ["R2_ENDPOINT"]).netloc}

    def claim(self, machine: str, force: bool = False) -> dict:
        if not machine:
            raise refuse(400, "no machine given")
        with self.lock:
            now = self._load()
            if now["machine"] not in ("", machine) and not force:
                raise refuse(409, "disk is used by another machine", machine=now["machine"])
            newest = next(reversed(self._checkpoints()), None)
            if now["used"] and not newest:   # 用过的盘一定有元数据。查不到就停下，不能当成空盘重新建
                raise refuse(500, "disk has no metadata")
            if now["machine"] != machine:
                now = {**now, "machine": machine, "generation": now["generation"] + 1}
                self._save(now)
            return {**self._key(), "volume": self.volume, "generation": now["generation"], "checkpoint": newest}

    def attached(self, generation: int) -> dict:
        with self.lock:
            now = self._load()
            if generation != now["generation"]:
                raise refuse(409, "disk is used by another machine", machine=now["machine"])
            self._save({**now, "used": True})
            last_of = {}   # 代 → 那一代的最后一版
            for name in self._checkpoints():
                last_of.setdefault(name.split("/")[1], []).append(name)
            generations = sorted(last_of)
            self.disk.delete(name for g in generations[:-1] for name in last_of[g][:-1])
            self.disk.delete(name for g in generations[:-3] for name in last_of[g][-1:])
            return {"ok": True}

    def renew(self, machine: str) -> dict:
        with self.lock:
            now = self._load()
            if now["machine"] != machine:
                raise refuse(409, "disk is used by another machine", machine=now["machine"])
            return self._key()
