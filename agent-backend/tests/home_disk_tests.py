#!/usr/bin/env python3
"""家目录那块盘归谁用（services/fileserver/homedisks.py），和机器里看改文件的小程序（services/runner/hatch_files.py）：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/home_disk_tests.py
桶是内存里的替身，小程序在临时文件夹里真跑。真的挂载用 tools/machine_check.py 验。
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import time
import types

SERVICES = pathlib.Path(__file__).resolve().parents[2] / "services"
sys.path[:0] = [str(SERVICES / "fileserver"), str(SERVICES / "runner")]
os.environ.update(HOME_API_TOKEN="t", R2_ACCOUNT_ID="acct", R2_ENDPOINT="https://acct.r2.example", R2_BUCKET="b",
                  R2_ACCESS_KEY_ID="main-id", R2_SECRET_ACCESS_KEY="main-secret-main-secret-main-secret")
import hatch_files  # noqa: E402
import homedisks  # noqa: E402
import r2api  # noqa: E402
import rules  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


class Bucket:
    def __init__(self, prefix): self.prefix, self.all = prefix, {}
    def open(self, name): return {"Body": types.SimpleNamespace(read=lambda: self.all[name])} if name in self.all else None
    def put(self, name, data, **_): self.all[name] = data
    def under(self, prefix=""): return [{"name": n} for n in self.all if n.startswith(prefix)], []
    def delete(self, names):
        for n in list(names):
            del self.all[n]


def no(fn, *a, **k):
    try:
        fn(*a, **k)
        return "没有拒绝"
    except rules.Refused as e:
        return e.code


# ---- 1 归谁用
records, blocks = Bucket("home-disks/"), Bucket("hatch-e2b-home/")
disk = homedisks.HomeDisk(records, blocks, r2api.temporary_credential)
check("从没用过", (disk.look()["machine"], disk.look()["generation"], disk.look()["host"]), ("", 0, "acct.r2.example"))
first = disk.claim("m1")
check("第一台：第一代，没有元数据可接", (first["generation"], first["checkpoint"]), (1, None))
check("凭证只开这块盘，主密钥不给", (first["prefix"], os.environ["R2_SECRET_ACCESS_KEY"] in json.dumps(first)), ("hatch-e2b-home", False))
check("凭证一天作废", 0 < first["expires_at"] - time.time() <= homedisks.CREDENTIAL_S)
blocks.put("checkpoints/00000001/00000001.db.gz", b"")
disk.attached(1)
check("另一台来要：拒绝", no(disk.claim, "m2"), 409)
check("同一台再来：还是这一代", disk.claim("m1")["generation"], 1)
blocks.put("checkpoints/00000001/00000002.db.gz", b"")
second = disk.claim("m2", force=True)
check("查实那台没了才接过来：进一代，从最新的一版接着写", (second["generation"], second["checkpoint"]), (2, "checkpoints/00000001/00000002.db.gz"))
check("旧机器活过来：换不到凭证，也登记不上", (no(disk.renew, "m1"), no(disk.attached, 1)), (409, 409))
for generation in range(2, 6):
    for n in (1, 2):
        blocks.put(f"checkpoints/{generation:08d}/{n:08d}.db.gz", b"")
records.put("hatch-e2b-home.json", json.dumps({"machine": "m5", "generation": 5, "used": True}).encode())
disk.attached(5)
check("只留最近三代，旧的每代只留最后一版", sorted(n.split("/", 1)[1][6:17] for n in blocks.all), ["03/00000002", "04/00000002", "05/00000001", "05/00000002"])
blocks.all.clear()
check("用过的盘查不到元数据：停下，不当成空盘重新建", no(disk.claim, "m5"), 500)

# ---- 2 机器里看和改文件
HOME = pathlib.Path(tempfile.mkdtemp()).resolve()
for d in ("workspace", "skills", ".ssh"):
    (HOME / d).mkdir()
(HOME / ".ssh/key").write_text("secret")
(HOME / "workspace/out").symlink_to(HOME / ".ssh")


def ask(op, path="", **more):
    letter = HOME / "letter"
    letter.write_text(json.dumps({"op": op, "path": path, **more}))
    r = subprocess.run([sys.executable, "-I", SERVICES / "runner/hatch_files.py", f"@{letter}"], env={"HOME": str(HOME)}, capture_output=True, text=True)
    assert not letter.exists(), "信读完没删"
    return json.loads(r.stdout)


check("界限和文件服务一致", (hatch_files.READ_MAX, hatch_files.WRITE_MAX, hatch_files.HASH_MAX), (rules.READ_MAX, rules.WRITE_MAX, rules.HASH_MAX))
check("~ 里只看得到工作文件夹和技能", ask("list")["entries"], ["skills/", "workspace/"])
check("登录文件看不到、改不了、绕软链接也不行", [ask(*a)["code"] for a in (("file", ".ssh/key"), ("file", "workspace/../.ssh/key"), ("file", "workspace/out/key"), ("delete", ".ssh"))], [400] * 4)
made = ask("write", "workspace/a/b.txt", content="一", must_be_new=True)
check("写、读，版本对得上", (ask("file", "workspace/a/b.txt")["content"], ask("file", "workspace/a/b.txt")["sha256"]), ("一", made["sha256"]))
check("已经有的不当新文件写；看过的那一版对不上不动", [ask("write", "workspace/a/b.txt", content="二", **k)["code"] for k in ({"must_be_new": True}, {"expected_sha256": "0" * 64})], [409, 409])
(HOME / "workspace/run.sh").write_text("x")
(HOME / "workspace/run.sh").chmod(0o755)
ask("write", "workspace/run.sh", content="y")
check("改内容不丢执行权限", oct((HOME / "workspace/run.sh").stat().st_mode & 0o777), "0o755")
check("有东西的文件夹要说明才删", [ask("delete", "workspace/a", **k)["code"] for k in ({}, {"recursive": True})], [409, 200])
check("改名不盖掉别的", (ask("mkdir", "workspace/c")["code"], ask("move", "workspace/run.sh", to="workspace/c")["code"], ask("move", "workspace/run.sh", to="skills/run.sh")["code"]), (200, 409, 200))
check("删软链接只删链接", (ask("delete", "workspace/out")["code"], (HOME / ".ssh/key").read_text()), (200, "secret"))
old = HOME / "workspace/old"
old.write_text("")
os.utime(old, (1, 1))
(HOME / "workspace/node_modules").mkdir()
(HOME / "workspace/node_modules/x").write_text("")
check("这一轮改过哪些：旧的、缓存的不算", ask("since", moment=time.time() - 60)["files"], ["/skills/run.sh"])
check("两个顶层文件夹自己不给删", ask("delete", "workspace", recursive=True)["code"], 400)
print("失败", BAD, flush=True)
sys.exit(bool(BAD))
