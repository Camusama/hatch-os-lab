#!/usr/bin/env python3
"""沙箱的守护进程列目录不越界；家目录从别处接过来、/workspace 是个链接时也一样。不连任何真服务：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/sandbox_files_tests.py
"""
import importlib.util
import json
import os
import pathlib
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

SERVICES = pathlib.Path(os.environ.get("SERVICES_DIR") or pathlib.Path(__file__).resolve().parents[2] / "services")
TMP = pathlib.Path(tempfile.mkdtemp(prefix="hatch-sandbox-files-")).resolve()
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


workspace = TMP / "root/workspace"
for d in (workspace / "skills/deep", TMP / "skills", TMP / "root/workspace-other"):
    d.mkdir(parents=True)
(TMP / "workspace").symlink_to("root/workspace")
(workspace / "skills/mine.py").write_text("")
(workspace / "run.sh").write_text("")
(TMP / "root/workspace-other/secret.txt").write_text("别人的")
(workspace / "escape").symlink_to(TMP / "root/workspace-other")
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

print("失败", BAD, flush=True)
shutil.rmtree(TMP, ignore_errors=True)
os._exit(bool(BAD))   # 有线程还开着，直接走；所以收尾要写在它前面
