#!/usr/bin/env python3
"""分层的守门测试：模块之间没有环、底层不反调上层、import 没有副作用。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/layers_tests.py
"""
import ast
import os
import pathlib
import sys
import threading

SRC = pathlib.Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull
BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


files = {".".join(p.relative_to(SRC).with_suffix("").parts).removesuffix(".__init__"): p
         for p in (SRC / "agent").rglob("*.py")}


def deps(mod: str) -> set[str]:
    """本模块 import 的 agent.* 模块，函数里的延迟 import 也算。"""
    out = set()
    pkg = mod if files[mod].name == "__init__.py" else mod.rpartition(".")[0]
    for n in ast.walk(ast.parse(files[mod].read_text())):
        if isinstance(n, ast.Import):
            names = [a.name for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            base = n.module or ""
            if n.level:
                up = pkg.split(".")[:len(pkg.split(".")) - n.level + 1]
                base = ".".join(up + ([n.module] if n.module else []))
            names = [f"{base}.{a.name}" if f"{base}.{a.name}" in files else base for a in n.names]
        else:
            continue
        out |= {x for x in names if x in files}
    return out - {mod, "agent"}


graph = {m: deps(m) for m in files}


def reach(m: str) -> set[str]:
    seen, todo = set(), [m]
    while todo:
        for d in graph[todo.pop()] - seen:
            seen.add(d)
            todo.append(d)
    return seen


check("没有 import 环", sorted(m for m in graph if m in reach(m)), [])
LOW = ("db", "lg_client", "edge_client", "home_client", "schema", "vmprovider", "loop_events", "policy.approval")
HIGH = {f"agent.{m}" for m in ("hub", "graph", "server", "auth")}
check("底层模块不碰接口层与装配层",
      {m: sorted(reach(f"agent.{m}") & HIGH) for m in LOW if reach(f"agent.{m}") & HIGH}, {})
check("只有 server.py 依赖装配层", sorted(m for m in graph if "agent.graph" in graph[m]), ["agent.server"])
check("裁决模块不依赖任何业务模块", graph["agent.policy.approval"], set())

before = set(threading.enumerate())
import agent.graph  # noqa: E402,F401
import agent.hub  # noqa: E402,F401
import urllib.request  # noqa: E402
check("import graph / hub 不起线程", set(threading.enumerate()) - before, set())
check("没有改全局网络库", urllib.request._opener, None)
print("失败", BAD, flush=True)
os._exit(bool(BAD))
