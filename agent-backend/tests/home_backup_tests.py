#!/usr/bin/env python3
"""HatchOS VM 家目录备份的离线测试：收全了才算、只留最近几份、没变不另存、取回来对得上才恢复、什么时候备份。R2 和打包都是假的：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/home_backup_tests.py
真的打包、解开要在真机器上验：tools/home_backup.py now / restore。
"""
import contextlib
import hashlib
import http.client
import io
import os
import pathlib
import sys
import threading
import time
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "services/fileserver"), str(ROOT / "agent-backend/src")]
os.environ.update(HOME_API_TOKEN="t", R2_ACCOUNT_ID="acct", R2_ENDPOINT="https://acct.r2.example", R2_BUCKET="b", R2_ACCESS_KEY_ID="i",
                  R2_SECRET_ACCESS_KEY="s" * 40, AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://x@127.0.0.1:9/x")
import homebackups  # noqa: E402
import r2api  # noqa: E402
from agent.compute import home_backup  # noqa: E402
from integrations.hatchos import vm_home  # noqa: E402
from integrations.r2 import files_client  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def said(fn, *a):
    try:
        fn(*a)
        return ""
    except Exception as exc:
        return str(exc)


class R2:
    def __init__(self): self.all = {}

    def upload_fileobj(self, source, bucket, key):
        data = b""
        while part := source.read(4):
            data += part
        self.all[key] = data

    def get_object(self, Bucket, Key):
        if Key not in self.all:
            raise type("Nope", (Exception,), {"response": {"ResponseMetadata": {"HTTPStatusCode": 404}}})
        return {"Body": io.BytesIO(self.all[Key]), "ContentLength": len(self.all[Key])}

    def list_objects_v2(self, Bucket, Prefix, **_):
        import datetime
        return {"Contents": [{"Key": k, "Size": len(v), "ETag": "e", "LastModified": datetime.datetime.now(datetime.timezone.utc)}
                             for k, v in self.all.items() if k.startswith(Prefix)]}

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            del self.all[o["Key"]]
        return {}


r2 = R2()


def serve(area):
    server = ThreadingHTTPServer(("127.0.0.1", 0), r2api.make_handler(r2, "b", area))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_port


port, other = serve("sandbox"), serve("cloud")
sandbox = files_client.sandbox = files_client.HatchOSArea(lambda: f"http://127.0.0.1:{port}")
disk = {"now": b"v1"}


def helper(script, access, save_to=None, stdin=None):
    if save_to:
        save_to.write(disk["now"])
    else:
        disk["now"] = stdin.read()


vm_home._in_helper = helper

# ---- 存
first = vm_home.back_up()
check("存进桶里，不在挂给机器的 files/ 下面", list(r2.all), [f"hatchos-vm/main/home/{first['id']}.tar.gz"])
check("内容没变就不另存", (vm_home.back_up(), len(r2.all)), (None, 1))
kept = sandbox.home_backups()[0]
check("列得出时间、大小、指纹", (kept["id"], kept["size_bytes"], kept["sha256"], abs(time.time() - kept["created_at"]) < 5),
      (first["id"], 2, hashlib.sha256(b"v1").hexdigest(), True))

c = http.client.HTTPConnection("127.0.0.1", port)
c.putrequest("PUT", "/home-backups")
for k, v in {"X-Home-Token": "t", "Content-Length": "100", "X-Sha256": "a" * 64}.items():
    c.putheader(k, v)
c.endheaders()
c.send(b"half")
c.sock.shutdown(1)
check("传到一半断了：报错，不留半份", (c.getresponse().status, len(r2.all)), (500, 1))
check("指纹不像样、空的：不收", [said(sandbox.save_home_backup, io.BytesIO(b"x"), 1, "../x") != "", len(r2.all)], [True, 1])
bare = files_client.HatchOSArea(lambda: f"http://127.0.0.1:{other}")
check("别的端没有这个口", said(bare.home_backups) != "")
os.environ["HOME_API_TOKEN"] = "wrong"
check("口令不对：看不到", said(sandbox.home_backups) != "")
os.environ["HOME_API_TOKEN"] = "t"
vm_home.SIZE_MAX = 1
check("太大：说清楚，不存", ("没有备份" in said(vm_home.back_up), len(r2.all)), (True, 1))
vm_home.SIZE_MAX = homebackups.SIZE_MAX

# ---- 只留最近几份；恢复
for i in range(homebackups.KEEP - 1):
    time.sleep(0.002)
    disk["now"] = b"more%d" % i
    vm_home.back_up()
oldest = sandbox.home_backups()[-1]["id"]
check("满了", (len(r2.all), oldest), (homebackups.KEEP, first["id"]))
disk["now"] = b"broken"
vm_home.restore(oldest)
now = sandbox.home_backups()
check("恢复最旧的那份：换之前先存现在的，最旧的正好被清掉也不碍事", (disk["now"], now[0]["sha256"], len(now), oldest in [b["id"] for b in now]),
      (b"v1", hashlib.sha256(b"broken").hexdigest(), homebackups.KEEP, False))
bad = now[1]["id"]
r2.all[f"hatchos-vm/main/home/{bad}.tar.gz"] = b"rotten"
check("取回来对不上：不动家目录", ("对不上" in said(vm_home.restore, bad), disk["now"]), (True, b"v1"))
check("没有那一份：不动", (said(vm_home.restore, "../../files/x") != "", disk["now"]), (True, b"v1"))

# ---- 什么时候备份
does = []
home_backup.vm_home = type("V", (), {"back_up": staticmethod(lambda: does.append(1))})
home_backup.platform_client = type("P", (), {"guards": staticmethod(lambda url: True)})
busy = {"why": None}
home_backup.machine = type("M", (), {"busy": staticmethod(lambda: busy["why"])})


def round_():
    started = home_backup.start_if_due()
    if home_backup._working:
        home_backup._working.join(5)
    return started, len(does)


check("最近一份不满一天：只看一眼，不备份", round_(), (True, 0))
check("看过了：到点之前不再看", round_(), (False, 0))
r2.all.clear()
home_backup._next_at, busy["why"] = 0, "有任务"
check("有活在跑：不备份", round_(), (False, 0))
busy["why"] = None
check("一份都没有、也没活：备份", round_(), (True, 1))
check("没变化也算备份过，明天再看", (round_(), home_backup._next_at > time.time() + 23 * 3600), ((False, 1), True))
home_backup._next_at = 0
home_backup.vm_home.back_up = lambda: 1 / 0
round_()
check("没存成：一小时后再试", 3000 < home_backup._next_at - time.time() <= 3600)
gate = threading.Event()
home_backup._next_at, home_backup.vm_home.back_up = 0, lambda: gate.wait(5) and None
check("正在备份：一直答「是」，整台先不睡", (home_backup.start_if_due(), home_backup.start_if_due()), (True, True))
gate.set()
home_backup._working.join(5)
check("说明里那句话", home_backup.said(), "还没有备份过。")
log = []
home_backup.cells = type("C", (), {"VM": "sandbox", "held_asleep": staticmethod(contextlib.contextmanager(
    lambda cell: (yield log.append(f"{cell} 按住")) or log.append("放开")))})
home_backup.vm_home.restore = lambda id_: log.append(id_)
home_backup.restore("b1")
check("恢复时沙箱一直被按着睡", log, ["sandbox 按住", "b1", "放开"])

print("失败", BAD)
sys.exit(bool(BAD))
