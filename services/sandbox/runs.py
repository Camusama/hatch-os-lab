"""正在跑的和刚跑完的命令，按编号记着：连接断了命令照跑，再来能接着听；也能按编号停。

编号由外面给。同一个编号只跑一次：重复来的是接着听。和租来的机器里 services/runner/hatch_run.py 是同样的规矩。
"""
import threading
import time
from collections import OrderedDict

import runner

KEEP = 50            # 记最近多少条
GATHER_S = 0.3       # 有新输出时再攒这么久一起给，免得一句一趟
STOP_WAIT_S = 4      # 停一条最多等多久：客气地停要 2 秒

_runs = OrderedDict()
_lock = threading.Lock()


class Run:
    def __init__(self):
        self.heard, self.over, self.result = runner.Heard(), threading.Event(), None

    def go(self, work):
        try:
            self.result = work(self.heard)
        except Exception as exc:   # 不写结局的话，来听的会一直等
            print(f"[runs] 没跑成：{exc!r}", flush=True)
            self.result = {**runner.said(b"", b""), "exit": None, "error": f"没跑成：{exc}"}
        self.over.set()

    def tell(self, at, wait_s):
        """等到有新的话、结束、或等够了。还在跑：{running, more, at}；结束了再加上结果。"""
        until = time.time() + wait_s
        while not self.over.is_set() and time.time() < until and not self.heard.more(at)[0]:
            self.over.wait(0.1)
        self.over.wait(max(0, min(GATHER_S, until - time.time())))
        over = self.over.is_set()   # 先看结束没有，再取话，才不会漏掉最后几句
        text, at = self.heard.more(at)
        return {**(self.result if over else {}), "running": not over, "more": text, "at": at}


def _claim(run_id):
    """→ (这个编号的 Run, 是不是新的)"""
    with _lock:
        if run_id in _runs:
            return _runs[run_id], False
        _runs[run_id] = run = Run()
        for old in [i for i, r in _runs.items() if r.over.is_set()][:max(0, len(_runs) - KEEP)]:
            del _runs[old]
        return run, True


def start(run_id, work):
    run, new = _claim(run_id)
    if new:
        threading.Thread(target=run.go, args=(work,), daemon=True).start()
    return run


def find(run_id):
    return _runs.get(run_id)


def stop(run_id):
    """返回是不是真停了。还没跑起来的：占下编号，它就不会再跑。"""
    run, new = _claim(run_id)
    if new:
        run.result = {**runner.said(b"", b""), "exit": None, "error": runner.STOPPED}
        run.over.set()
        return True
    if run.over.is_set():
        return False
    run.heard.stopping.set()
    return run.over.wait(STOP_WAIT_S) and (run.result or {}).get("error") == runner.STOPPED
