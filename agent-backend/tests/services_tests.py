#!/usr/bin/env python3
"""services/ 与周边脚本的守门测试：镜像里带得全、函数不长回去、逐跳时限口径一致、edge 的门还在。不连任何真服务：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/services_tests.py
"""
import ast
import importlib.util
import json
import os
import pathlib
import re
import sys
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
SERVICES = ROOT / "services"
MAX_FUNCTION_LINES = 55
MAX_NESTING = 4
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 1 写法：函数一眼看得完，嵌套不深（services 之外，语音、脚本、连接管理、迁移也一起看）
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
BLOCK = (ast.If, ast.For, ast.While, ast.With, ast.Try)


def nesting(node, depth=0):
    deepest = depth
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (*FUNCTION, ast.ClassDef, ast.Lambda)):
            continue
        is_elif = isinstance(node, ast.If) and isinstance(child, ast.If) and node.orelse == [child]
        deepest = max(deepest, nesting(child, depth + (isinstance(child, BLOCK) and not is_elif)))
    return deepest


python_files = [f for pattern in ("services/*/*.py", "agent-backend/voice/*.py", "tools/*.py",
                                  "controlplane/*.py", "db/*.py", "teaching-orchestrator/*.py")
                for f in sorted(ROOT.glob(pattern))]
sources = {f: ast.parse(f.read_text()) for f in python_files}
functions = [(f"{f.parent.name}/{f.name} {n.name}", n) for f, tree in sources.items()
             for n in ast.walk(tree) if isinstance(n, FUNCTION)]
check(f"函数不超过 {MAX_FUNCTION_LINES} 行",
      [name for name, n in functions if n.end_lineno - n.lineno + 1 > MAX_FUNCTION_LINES], [])
check(f"嵌套不超过 {MAX_NESTING} 层", [name for name, n in functions if nesting(n) > MAX_NESTING], [])

# ---- 2 每个镜像都带全了自己 import 的本地文件，没有用不到的
for service in sorted(p for p in SERVICES.iterdir() if p.is_dir()):
    local = {f.stem for f in service.glob("*.py")}
    imported = {alias.name for f in service.glob("*.py") for n in ast.walk(sources[f])
                if isinstance(n, ast.Import) for alias in n.names}
    imported |= {n.module for f in service.glob("*.py") for n in ast.walk(sources[f])
                 if isinstance(n, ast.ImportFrom)}
    check(f"{service.name}：没有没人用的模块", sorted(local - imported), ["homeapi" if service.name == "fileserver" else "app"])
    for dockerfile in service.glob("Dockerfile*"):
        check(f"{service.name}/{dockerfile.name}：代码整个拷进镜像",
              bool(re.search(r"^COPY (\.|\*\.py) /app", dockerfile.read_text(), re.M)))

# ---- 3 起一个 edge，看门还在不在；上游换成记录器
os.environ.update(MAIN_AGENT_TOKEN="main", EDGE_DELIVER_TOKEN="deliver")


def load(service, module):
    sys.path.insert(0, str(SERVICES / service))
    spec = importlib.util.spec_from_file_location(f"{service}_{module}", SERVICES / service / f"{module}.py")
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    sys.path.pop(0)
    return loaded


edge = load("edge", "app")
asked = []
edge.ask_sentinel = lambda path, obj=None, timeout=10: asked.append((path, obj, timeout)) or {}
edge.call = edge.sign = lambda *a, **k: asked.append(a) or {}
server = ThreadingHTTPServer(("127.0.0.1", 0), edge.Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()


def status(method, path, headers=None, body=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{server.server_port}{path}", method=method, headers=headers or {},
        data=json.dumps(body or {}).encode() if method == "POST" else None)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status
    except urllib.error.HTTPError as e:
        return e.code


GUARDED = [*(("GET", p) for p in edge.SANDBOX_READS), *(("POST", p) for p in edge.SANDBOX_WRITES),
           ("GET", "/status"), ("GET", "/policy"), ("GET", "/audit"), ("GET", "/inbox"), ("POST", "/human-decision"), ("POST", "/deliver"),
           ("POST", "/chat"), *((m, f"/{verb}-{who}") for who in ("bob", "alice", "nobody")
                                for m, verb in (("GET", "received"), ("POST", "ask"), ("POST", "propose"), ("POST", "send"))),
           *((m, f"/{t}/checkpoints{rest}") for t in ("sandbox", "home")
             for m, rest in (("GET", ""), ("POST", ""), ("POST", "/c1/restore"), ("DELETE", "/c1")))]
check("不带口令：主 agent 专属的路由和投递一律 403", {status(*route) for route in GUARDED}, {403})
check("被拒的请求没有往上游走", asked, [])
check("主 agent 的口令不能拿来投递", status("POST", "/deliver", {"X-Main-Agent-Token": "main"}), 403)
main = {"X-Main-Agent-Token": "main"}
check("带口令放行，并按路径换成受审的动作名",
      (status("POST", "/sandbox/exec?env=fork-1", {**main, "X-Approval-Id": "7"}, {"cmd": "ls", "timeout": 30}), asked.pop()),
      (200, ("/call", {"action": "sandbox_exec", "env": "fork-1", "payload": {"cmd": "ls", "timeout": 30}, "approval": "7"}, 40)))

check("策略、审计、收件箱：带口令照常", [status("GET", p, main) for p in ("/policy", "/audit", "/inbox")], [200] * 3)
asked.clear()
check("问答、提议、发送、收件记录：带口令照常，路由到对的 peer",
      ([status(m, p, main) for m, p in (("POST", "/chat"), ("GET", "/received-alice"), ("POST", "/propose-bob"), ("POST", "/send-alice"))],
       [a[0].split("//")[1] for a in asked]),
      ([200] * 4, ["runtime-cell:8004/chat", "peer-alice:8005/received", "peer-bob:8005/propose", "peer-alice:8005/send"]))
check("带了口令、没有这个 peer：404", (status("GET", "/received-nobody", main), status("POST", "/ask-nobody", main)), (404, 404))
check("口令不对也是 403", status("GET", "/inbox", {"X-Main-Agent-Token": "x"}), 403)

calls = [(f.name, ast.unparse(n)) for f in (ROOT / "agent-backend/src/agent").rglob("*.py") for n in ast.walk(ast.parse(f.read_text()))
         if isinstance(n, ast.Call) and ast.unparse(n.func) == "edge_client.request"]
check("后端找 edge 都带口令", (len(calls) > 8, [c for c in calls if "main_agent=" not in c[1]]), (True, []))
scripts = {f.relative_to(ROOT).as_posix(): f.read_text() for g in ("*.sh", "deploy/vps/*.sh") for f in ROOT.glob(g)}
check("脚本直连 edge 也带口令（健康检查除外）", [(n, line.strip()[:80]) for n, s in scripts.items() for line in s.splitlines()
      if re.search(r":18088/(?!health)", line) and "X-Main-Agent-Token" not in line], [])

# ---- 4 命令时限：edge 与 sentinel 各算一份，口径要一样
for name in ("httpjson", "transport", "upstream", "peer_session"):
    sys.modules.pop(name, None)
_makedirs = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith("/state") else _makedirs(p, *a, **k)
forward = load("sentinel", "forward")
os.makedirs = _makedirs
cases = [{}, {"timeout": 0}, {"timeout": 30}, {"timeout": 999}, {"timeout": None}, {"timeout": "x"}]
check("edge 与 sentinel 算出的命令时限一致", [edge.exec_timeout(c) for c in cases], [forward.exec_timeout(c) for c in cases])
check("检查点时限逐跳放宽", forward.CHECKPOINT_TIMEOUT_S < edge.CHECKPOINT_TIMEOUT_S < 140)

print("失败", BAD, flush=True)
os._exit(bool(BAD))
