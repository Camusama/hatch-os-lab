#!/usr/bin/env python3
"""存储侧的离线测试：检查点恢复前后目录严格一致、沙箱列目录不越界、排队写入不乱序。不连任何真服务：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/storage_tests.py
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import threading
import urllib.error
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer

SERVICES = pathlib.Path(os.environ.get("SERVICES_DIR") or pathlib.Path(__file__).resolve().parents[2] / "services")
TMP = pathlib.Path(tempfile.mkdtemp(prefix="hatch-storage-")).resolve()
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def load(service, module, **paths):
    """装一个服务模块；paths 把源码里写死的容器路径换成临时目录。"""
    source = (SERVICES / service / f"{module}.py").read_text()
    for old, new in paths.items():
        source = source.replace(f'"/{old}', f'"{new}')
    loaded = importlib.util.module_from_spec(importlib.util.spec_from_loader(module, loader=None))
    sys.modules[module] = loaded
    exec(compile(source, f"{service}/{module}.py", "exec"), loaded.__dict__)
    return loaded


def tree(root):
    """目录里的一切：类型、权限、内容或链接目标、硬链接数。"""
    out = {}
    for p in sorted(root.rglob("*")):
        info = p.lstat()
        body = (os.readlink(p) if p.is_symlink() else p.read_bytes() if p.is_file() else None)
        out[str(p.relative_to(root))] = (oct(info.st_mode), body, p.is_file() and info.st_nlink)
    return out


# ---- 1 检查点：工作区里有顶层 skills/，和技能库同名
workspace, library = TMP / "workspace", TMP / "skills"
for d in (workspace / "skills/deep", workspace / "workspace", library, workspace / "empty"):
    d.mkdir(parents=True)
(workspace / "skills/mine.py").write_text("工作区里的")
(workspace / "skills/deep/x.txt").write_text("x")
(workspace / "workspace/inner.txt").write_text("同名套娃")
(workspace / "run.sh").write_text("#!/bin/sh\n")
(workspace / "run.sh").chmod(0o750)
(workspace / "link").symlink_to("skills/mine.py")
os.link(workspace / "skills/mine.py", workspace / "hard.py")
(library / "weather.py").write_text("技能库里的")
before = tree(workspace), tree(library)
checkpoints = load("sandbox", "checkpoints")
store = checkpoints.Store(str(TMP / "ckpt"), "sbx", "sandbox", {"workspace": str(workspace), "skills": str(library)})
made = store.create("留底")
(workspace / "skills/mine.py").write_text("改乱了")
(workspace / "extra.txt").write_text("多出来的")
(library / "weather.py").unlink()
restored = store.restore(made["id"])
check("恢复后工作区和建检查点时严格一致", tree(workspace), before[0])
check("恢复后技能库严格一致，没有多出工作区的文件", tree(library), before[1])
check("报的文件数和打包时一致", restored["files"], made["files"])
store.restore(made["id"])
check("再恢复一次结果相同", (tree(workspace), tree(library)), before)

# ---- 2 沙箱列目录：不能凭相同的路径前缀跑到工作区外
(TMP / "workspace-other").mkdir()
(TMP / "workspace-other/secret.txt").write_text("别人的")
(workspace / "escape").symlink_to(TMP / "workspace-other")
load("sandbox", "httpjson")
load("sandbox", "runner", workspace=TMP / "workspace")
app = load("sandbox", "app", skills=TMP / "skills", checkpoints=TMP / "ckpt")
server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()


def files(path):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/files?path={path}", timeout=5) as r:
            return json.loads(r.read())["entries"]
    except urllib.error.HTTPError as e:
        return e.code


check("工作区内照常列", files("skills"), ["deep", "mine.py"])
check("空路径列工作区根", "run.sh" in files(""))
check("前缀相同的隔壁目录列不到", files("../workspace-other"), 400)
check("经软链接也出不去", files("escape"), 400)

# ---- 3 排队写入：同一毫秒、时钟往回拨，先后都不乱
export = TMP / "export"
(export / "home").mkdir(parents=True)
load("fileserver", "home_volume", export=export)
staging = load("fileserver", "staging", export=export)
clock = [1_800_000_000.0]
real_time, staging.time = staging.time, type("Clock", (), {"time": staticmethod(lambda: clock[0]), "sleep": None})
for n in range(40):
    staging.enqueue("memory/notes.md", f"第 {n} 版", None)
clock[0] -= 60
staging.enqueue("memory/notes.md", "最后一版", None)
staging.time = real_time
order = [rec["content"] for _f, rec in staging.pending()]
check("同一毫秒的 40 次加一次时钟回拨，按到达先后排", order, [f"第 {n} 版" for n in range(40)] + ["最后一版"])
staging.home_mounted = lambda: False
check("盘没挂上：不落盘，留在队列里", (staging.apply_pending(), len(staging.pending())), ({}, 41))
staging.home_mounted = lambda: True
done = staging.apply_pending()
check("计算 VM 不在也照样落盘，并逐条说结果", (len(done), set(done.values())), (41, {"applied"}))
check("落盘后留下的是最后写的那份", (export / "home/memory/notes.md").read_text(), "最后一版")

print("失败", BAD, flush=True)
os._exit(bool(BAD))
