#!/usr/bin/env python3
"""存储侧的离线测试：检查点恢复前后目录严格一致、沙箱列目录不越界、排队写入不乱序。不连任何真服务：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/storage_tests.py
"""
import contextlib
import importlib.util
import json
import os
import pathlib
import shutil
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
checkpoints = load("fileserver/own_disk", "checkpoints")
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
load("sandbox", "processes")
load("sandbox", "runner", workspace=TMP / "workspace")
load("sandbox", "runs")
load("sandbox", "software")
app = load("sandbox", "app", skills=TMP / "skills")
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
os.environ["HOME_API_TOKEN"] = "t"
load("fileserver", "rules")
files = load("fileserver/own_disk", "files")
home_volume = load("fileserver/own_disk", "home_volume", export=export)
staging = load("fileserver/own_disk", "staging", export=export)
clock = [1_800_000_000.0]
real_time, staging.time = staging.time, type("Clock", (), {"time": staticmethod(lambda: clock[0]), "sleep": None})
for n in range(40):
    staging.enqueue("memory/notes.md", f"第 {n} 版", None)
clock[0] -= 60
staging.enqueue("memory/notes.md", "最后一版", None)
staging.time = real_time
order = [rec["content"] for _f, rec in staging.pending()]
check("同一毫秒的 40 次加一次时钟回拨，按到达先后排", order, [f"第 {n} 版" for n in range(40)] + ["最后一版"])
home_volume.home_mounted = staging.home_mounted = lambda: False
check("盘没挂上：不落盘，留在队列里", (staging.apply_pending(), len(staging.pending())), ({}, 41))
home_volume.home_mounted = staging.home_mounted = lambda: True
done = staging.apply_pending()
check("计算 VM 不在也照样落盘，并逐条说结果", (len(done), set(done.values())), (41, {"applied"}))
check("落盘后留下的是最后写的那份", (export / "home/memory/notes.md").read_text(), "最后一版")

# ---- 盘背后的进程死了：等网络回来再重启容器，正常卸载不误判
volume_watch = load("fileserver/own_disk", "volume_watch")
procs = TMP / "proc"
for pid, stat in (("1", "1 (python3) S 0"), ("54", "54 (nbd-client) Z 1"), ("50", "50 (nbdkit) S 49")):
    (procs / pid).mkdir(parents=True)
    (procs / pid / "stat").write_text(stat)
mounted = "/"   # 随便一个确实是挂载点的地方
check("挂盘进程活着，不算坏", volume_watch.broken(mounted, str(procs)), False)
(procs / "50/stat").write_text("50 (nbdkit) Z 49")
check("还挂着但进程死了，算坏", volume_watch.broken(mounted, str(procs)), True)
check("已经卸了盘的不算坏", volume_watch.broken(str(procs), str(procs)), False)
network, steps = iter([False, False, True]), []
volume_watch.broken = lambda: len(steps) > 1
volume_watch.reachable = lambda: next(network)
volume_watch.watch(leave=lambda code: steps.append(("退出", code)), sleep=lambda _s: steps.append("等"))
check("没坏时不动；坏了等到连得上才退", steps, ["等"] * 4 + [("退出", 1)])

# ---- 4 增删改查：经真的接口走一遍，沙箱的文件和家目录共用这一套
load("fileserver", "httpjson")
load("fileserver/own_disk", "checkpoints")
load("fileserver/own_disk", "versions")
load("fileserver", "filesapi")
BOX = TMP / "box"
BOX.mkdir()
sandboxapi = load("fileserver/own_disk", "sandboxapi")
box = ThreadingHTTPServer(("127.0.0.1", 0), sandboxapi.make_handler(str(BOX.resolve()), lambda: True))
threading.Thread(target=box.serve_forever, daemon=True).start()


def ask(path, body=None, token="t", port=box.server_port):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-Home-Token": token},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code


def look(path):
    return ask(f"/file?path={urllib.parse.quote(path)}")


check("口令不对：什么都不给", (ask("/list?path=", token="x"), ask("/write", {"path": "workspace/a", "content": ""}, token="")), (403, 403))
made = ask("/write", {"path": "workspace/甲/a.txt", "content": "一\r\n", "must_be_new": True})
check("新建，连同缺的文件夹；换行原样", look("workspace/甲/a.txt")["content"], "一\r\n")
check("说好是新文件，那里已经有了就不盖", ask("/write", {"path": "workspace/甲/a.txt", "content": "盖掉", "must_be_new": True}), 409)
(BOX / "workspace/甲/a.txt").write_text("沙箱刚改过")
check("我看过之后别人改了：不盖", ask("/write", {"path": "workspace/甲/a.txt", "content": "盖掉", "expected_sha256": made["sha256"]}), 409)
check("也不删", ask("/delete", {"path": "workspace/甲/a.txt", "expected_sha256": made["sha256"]}), 409)
now = look("workspace/甲/a.txt")
check("拿着最新那版就能改", "sha256" in ask("/write", {"path": "workspace/甲/a.txt", "content": "二", "expected_sha256": now["sha256"]}))
(BOX / "workspace/run.sh").write_text("echo 1")
(BOX / "workspace/run.sh").chmod(0o755)
ask("/write", {"path": "workspace/run.sh", "content": "echo 2"})
check("改内容不丢执行权限", oct((BOX / "workspace/run.sh").stat().st_mode & 0o777), "0o755")
check("改名；目标已有就不动", (ask("/move", {"path": "workspace/run.sh", "to": "workspace/bin/go.sh"})["path"],
                     ask("/move", {"path": "workspace/bin/go.sh", "to": "workspace/甲/a.txt"})), ("workspace/bin/go.sh", 409))
check("文件夹不能挪进自己里面", ask("/move", {"path": "workspace/甲", "to": "workspace/甲/乙"}), 400)
check("新建文件夹；重复建报已存在", (ask("/mkdir", {"path": "workspace/空的"})["path"], ask("/mkdir", {"path": "workspace/空的"})), ("workspace/空的", 409))
check("非空的文件夹要写明才删", (ask("/delete", {"path": "workspace/甲"}), ask("/delete", {"path": "workspace/甲", "recursive": True})["deleted"]), (409, True))
check("根和顶层文件夹删不了、挪不了；树外的写不了", [ask("/delete", {"path": p, "recursive": True}) for p in ("", "/", "workspace", "skills/", "../x", "checkpoints/x", "versions/x", "workspace/../../x")], [400] * 8)
check("根下只看得到这两个文件夹", ask("/list?path=")["entries"], ["skills/", "workspace/"])
check("存档和版本从接口上看不到", (ask("/list?path=checkpoints"), look("versions/x")), (400, 400))
(TMP / "outside").mkdir()
(TMP / "outside/secret").write_text("家目录里的")
(BOX / "workspace/esc").symlink_to(TMP / "outside")
check("沙箱里放个指到外面的软链接：看不到、写不过去", (ask("/list?path=workspace/esc"), look("workspace/esc/secret"), ask("/write", {"path": "workspace/esc/new", "content": "x"}),
                                       ask("/delete", {"path": "workspace/esc/secret"})), (400, 400, 400, 400))
check("删软链接删的是它自己", (ask("/delete", {"path": "workspace/esc"})["deleted"], (TMP / "outside/secret").read_text()), (True, "家目录里的"))
(BOX / "workspace/pic.bin").write_bytes(b"\x89PNG\x00\xff")
(BOX / "workspace/long.txt").write_text("长" * 400_000)
check("不是文本、太长，都写明", ([look("workspace/pic.bin")[k] for k in ("binary", "content")], look("workspace/long.txt")["truncated"], look("workspace/long.txt")["binary"]), ([True, ""], True, False))
raw = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{box.server_port}/raw?path=workspace/long.txt", headers={"X-Home-Token": "t"})).read()
check("下载是整份", len(raw), 1_200_000)

# ---- 5 历史版本：记一版很轻，能看差别，能整棵退回，退错了还能退回来
W = BOX / "workspace"
(W / "bin/link").symlink_to("go.sh")
(W / "venv").mkdir()
(W / "venv/big").write_text("缓存")
v1 = ask("/versions", {"label": "第一轮"})
check("没变就不另记", ask("/versions", {"label": "第二轮"})["id"], v1["id"])
check("缓存文件夹不记，并写明", v1["skipped"], ["workspace/venv"])
before = tree(W / "bin")
(W / "bin/go.sh").write_text("改坏了")
(W / "long.txt").unlink()
(W / "extra/deep").mkdir(parents=True)
(W / "extra/deep/n.txt").write_text("新的")
(W / "venv/big").write_text("缓存变了")
check("退回去会怎样", ask(f"/versions/{v1['id']}"), {"changed": ["workspace/bin/go.sh"], "back": ["workspace/long.txt"], "gone": ["workspace/extra/deep/n.txt"]})
back = ask(f"/versions/{v1['id']}/restore", {})
check("退回后内容、权限、链接都一样", tree(W / "bin"), before)
check("多出来的没了，删掉的回来了，没记的不动", ((W / "extra").exists(), (W / "long.txt").stat().st_size, (W / "venv/big").read_text()), (False, 1_200_000, "缓存变了"))
ask(f"/versions/{back['before']}/restore", {})
check("退错了还能退回来", ((W / "bin/go.sh").read_text(), (W / "extra/deep/n.txt").read_text(), (W / "long.txt").exists()), ("改坏了", "新的", False))
(W / "bin/go.sh").write_text("改坏啦")   # 长度相同、紧接着改：也要认得出来
check("长度没变也认得出改过", ask("/versions", {})["unchanged"], False)
sys.modules["versions"].KEEP = 4
for n in range(9):
    (W / "n.txt").write_text(f"第 {n} 版")
    ask("/versions", {"label": str(n)})
kept = ask("/versions")["versions"]
check("只留最近一批，最老的那版照样能退", (len(kept) <= 4, ask(f"/versions/{kept[-1]['id']}/restore", {})["restored"], (W / "n.txt").read_text()), (True, kept[-1]["id"], f"第 {kept[-1]['label']} 版"))
check("编号不对", (ask("/versions/../../etc"), ask("/versions/1/restore", {})), (404, 404))

# ---- 6 沙箱的留底也归这里：睡着也能建、能列、能恢复
made = ask("/checkpoints", {"name": "留底"})
(W / "n.txt").write_text("后来的")
check("恢复留底", (ask(f"/checkpoints/{made['id']}/restore", {})["restored"], (W / "n.txt").read_text() != "后来的"), (made["id"], True))
check("留底列得出来", [c["id"] for c in ask("/checkpoints")["checkpoints"]], [made["id"]])

# ---- 7 文件页面的接口：真的文件服务，前面换成后端那层
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from starlette.applications import Starlette  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from agent.api import files_api
from agent.compute import cells
from integrations.r2 import files_client  # noqa: E402

os.environ.update(SANDBOX_FILES_URL=f"http://127.0.0.1:{box.server_port}", HOME_API_TOKEN="t")
HELD = []


@contextlib.contextmanager
def held(cell):
    HELD.append(cell)
    yield


cells.held_asleep = held
page = TestClient(Starlette(routes=files_api.ROUTES))
AT = "/hub/files/sandbox/"


def post(what, **body):
    return page.post(AT + what, json=body)


check("页面新建", (post("write", path="workspace/p.txt", content="一", new=True).status_code, (W / "p.txt").read_text()), (200, "一"))
check("同名的不盖", post("write", path="workspace/p.txt", content="二", new=True).status_code, 409)
check("改旧文件不说看到哪一版，不给改", post("write", path="workspace/p.txt", content="二").status_code, 400)
seen = page.get(AT + "file", params={"path": "workspace/p.txt"}).json()["sha256"]
(W / "p.txt").write_text("沙箱里改的")
check("看过之后被改过，不覆盖", (post("write", path="workspace/p.txt", content="二", expected=seen).status_code, (W / "p.txt").read_text()), (409, "沙箱里改的"))
(W / "p.txt").write_text("沙箱又改了")
check("删掉", (post("delete", path="workspace/p.txt").status_code, (W / "p.txt").exists()), (200, False))
newest = page.get(AT + "versions").json()["versions"][0]
check("删之前记了一版，找得回来；退回时沙箱睡着", (newest["label"], post(f"versions/{newest['id']}/restore").status_code, (W / "p.txt").read_text(), HELD),
      ("在页面上删 workspace/p.txt 之前", 200, "沙箱又改了", ["sandbox"]))
(W / "网页.html").write_text("<script>1</script>")
got = page.get(AT + "raw", params={"path": "workspace/网页.html"})
check("下载只当附件存，不在本站打开", (got.text, got.headers["content-disposition"].split(";")[0], got.headers["content-type"]), ("<script>1</script>", "attachment", "application/octet-stream"))
check("没有的地方、没有的文件", (page.get("/hub/files/nope/list").status_code, page.get(AT + "file", params={"path": "workspace/none"}).status_code), (404, 404))

print("失败", BAD, flush=True)
shutil.rmtree(TMP, ignore_errors=True)
os._exit(bool(BAD))   # 有线程还开着，直接走；所以收尾要写在它前面
