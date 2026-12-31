#!/usr/bin/env python3
"""分层与易读的守门测试：谁能依赖谁、谁能写哪张表、函数别太长、异常别吞掉、import 没有副作用。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/layers_tests.py
"""
import ast
import os
import pathlib
import re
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
LOW = ("db", "env", "lg_client", "lg_store", "edge_client", "home_client", "voice_client", "loginagent_client",
       "controlplane_client", "docker_cli", "containers", "schema", "vmprovider", "loop_events", "loop_settings",
       "policy.approval", "policy.decisions", "vmops", "cells", "conversations", "tasks", "subconversations", "teammates",
       "custom_agents", "home_skills", "files_client", "file_points", "recovery", "mailbox", "links", "link_rules", "platform_client", "machine")
HIGH = {f"agent.{m}" for m in ("api", "graph", "server", "auth", "warden", "subagents", "spawning", "child_reports",
                               "tools.registry")}
check("底层模块不碰接口层与装配层",
      {m: sorted(reach(f"agent.{m}") & HIGH) for m in LOW if reach(f"agent.{m}") & HIGH}, {})
check("只有 server.py 依赖装配层", sorted(m for m in graph if "agent.graph" in graph[m]), ["agent.server"])
check("裁决模块不依赖任何业务模块", graph["agent.policy.approval"], set())

def text(m): return files[m].read_text()


check("动 VM 只经 vmops（授权 + 审计）；睡醒与只读查看除外",
      sorted(m for m in graph if "agent.vmprovider" in graph[m]),
      ["agent.arch_info", "agent.arch_status", "agent.cells", "agent.computes", "agent.forks", "agent.link_api", "agent.vmops"])
check("各后端的实现只有注册表认识", sorted(m for m in graph if graph[m] & {"agent.vm_local", "agent.vm_sprites", "agent.vm_connector", "agent.vm_microvm"}),
      ["agent.vmprovider"])
check("只有 docker_cli 起子进程；云端走 HTTP，用户电脑上的命令由连接器跑", sorted(m for m in files if "subprocess" in text(m)),
      ["agent.docker_cli"])
check("云端的接口只有它的 provider 用", sorted(m for m in graph if "agent.sprites_client" in graph[m]), ["agent.vm_sprites"])
# 「Sprites」单独成词是给人看的显示名，允许；代码里的标识（sprites、vm_sprites、SpritesProvider……）不允许
check("上层不看后端叫什么名字", sorted(m for m in files if m not in ("agent.vmprovider", "agent.vm_sprites", "agent.sprites_client")
      and "sprite" in re.sub(r"(?<![A-Za-z0-9_.])Sprites(?![A-Za-z0-9_.(])", "", text(m)).lower()), [])
check("运行时不建表", sorted(m for m in files if "create table" in text(m).lower()), [])
check("检查点表的 SQL 只在 lg_store", sorted(m for m in files if m != "agent.lg_store"
      and any(f"{k} checkpoint" in text(m) for k in ("from", "join", "into"))), [])
check("单个文件不超过 400 行", sorted(m for m in files if text(m).count("\n") > 400), [])

# ---- 工具只管说明和措辞；决策不碰 I/O；接口只做转换
NOT_FOR_TOOLS = {f"agent.{m}" for m in ("db", "lg_client", "lg_store", "docker_cli", "vmprovider", "vm_base", "vm_local",
                                        "vm_sprites", "vm_connector", "vm_microvm")}
check("工具不直接碰库、编排服务和 VM 后端",
      {m: sorted(graph[m] & NOT_FOR_TOOLS) for m in files if m.startswith("agent.tools.") and graph[m] & NOT_FOR_TOOLS}, {})
trees = {m: ast.parse(text(m)) for m in files}


def imports(m: str) -> set[str]:
    """import 的顶层包名与完整模块名，含函数里的延迟 import。"""
    out = set()
    for n in ast.walk(trees[m]):
        names = [a.name for a in n.names] if isinstance(n, ast.Import) else \
            [n.module, *(f"{n.module}.{a.name}" for a in n.names)] if isinstance(n, ast.ImportFrom) and n.module else []
        out |= {x for name in names for x in (name, name.split(".")[0])}
    return out


IO = {"os", "subprocess", "socket", "urllib", "http", "psycopg", "pathlib", "langgraph"}
check("纯决策不碰 I/O", {m: sorted((reach(m) - {"agent.deny_ledger", "agent.env"}) | (imports(m) & IO))
                   for m in ("agent.policy.approval", "agent.policy.decisions")},
      {"agent.policy.approval": [], "agent.policy.decisions": []})
check("接口层不写 SQL、不直接连库和 VM", sorted(graph["agent.api"] & NOT_FOR_TOOLS), [])
check("对外的 HTTP 只由客户端发", sorted(
    m for m in files if imports(m) & {"urllib.request", "http.client", "requests", "httpx", "socket"}
    and not m.endswith("_client")), ["agent.decide", "agent.fetch"])
check("会起线程的只有这几处", sorted(m for m in files if "threading.Thread(" in text(m)),
      ["agent.mcp_tools", "agent.pace", "agent.spawning", "agent.warden", "agent.warden_lease"])

# ---- 每张表谁能写。加新的写入方之前先想想能不能调已有的那个
WRITERS = {
    "agent_tasks": "conversations maintenance tasks", "agent_task_events": "conversations maintenance tasks",
    "approval_levels": "approval_levels conversations policy.gate", "approved_commands": "grants policy.approval",
    "card_decisions": "card_decisions",
    "connector_audit": "links", "connector_codes": "links", "connector_invokes": "links", "connector_nodes": "links",
    "cell_activity": "cells forks warden", "conversations": "conversations", "decide_log": "decide", "dispatch_mail": "mailbox", "file_points": "file_points", "forks": "forks",
    "loop_events": "conversations loop_events", "pace_state": "pace", "queued_messages": "conversations message_queue", "routine_state": "routines", "routines": "routines",
    "subconversations": "child_reports conversations maintenance policy.gate subconversations", "teammates": "teammates",
    "thread_compute": "computes conversations", "vm_audit": "vmops", "warden_lease": "warden_lease"}


def sql_of(m: str) -> str:
    """本文件里全部字符串常量（相邻的已拼好）。"""
    return "\n".join("".join(v.value for v in n.values if isinstance(v, ast.Constant)) if isinstance(n, ast.JoinedStr) else n.value
                     for n in ast.walk(trees[m])
                     if isinstance(n, ast.JoinedStr) or isinstance(n, ast.Constant) and isinstance(n.value, str))


wrote: dict[str, set] = {}
for m in files:
    for table in re.findall(r"\b(?:insert into|delete from) (\w+)|\bupdate (\w+) set\b", sql_of(m)):
        wrote.setdefault(table[0] or table[1], set()).add(m.removeprefix("agent."))
check("每张表只由固定的几个文件写", {k: " ".join(sorted(v)) for k, v in wrote.items()}, WRITERS)

# ---- 易读
FN = (ast.FunctionDef, ast.AsyncFunctionDef)
NEST = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.With, ast.AsyncWith, ast.Try)


def nesting(n, d=0) -> int:
    deepest = d
    for c in ast.iter_child_nodes(n):
        if isinstance(c, (*FN, ast.ClassDef, ast.Lambda)):
            continue
        is_elif = isinstance(n, ast.If) and n.orelse == [c]
        deepest = max(deepest, nesting(c, d + (isinstance(c, NEST) and not is_elif)))
    return deepest


def functions():
    for m, tree in trees.items():
        for n in ast.walk(tree):
            if isinstance(n, FN):
                yield f"{m}.{n.name}", n


def private_uses(m: str) -> set[str]:
    """用了别的 agent 模块里下划线开头的名字。"""
    aliases = {(a.asname or a.name).split(".")[-1] for n in ast.walk(trees[m]) if isinstance(n, ast.ImportFrom)
               and (n.module or "").split(".")[0] == "agent" for a in n.names}
    out = {a.name for n in ast.walk(trees[m]) if isinstance(n, ast.ImportFrom)
           and (n.module or "").split(".")[0] == "agent" for a in n.names if a.name.startswith("_")}
    return out | {f"{n.value.id}.{n.attr}" for n in ast.walk(trees[m]) if isinstance(n, ast.Attribute)
                  and isinstance(n.value, ast.Name) and n.value.id in aliases and n.attr.startswith("_")}


def swallowed(m: str) -> list[int]:
    """except 里只有 pass / continue：出了事一声不吭。"""
    return [n.lineno for n in ast.walk(trees[m]) if isinstance(n, ast.ExceptHandler)
            and all(isinstance(s, (ast.Pass, ast.Continue)) for s in n.body)]


check("函数不超过 50 行（系统提示词是一整段文字，除外）",
      sorted(name for name, n in functions() if n.end_lineno - n.lineno >= 50), ["agent.prompts.system_prompt"])
check("嵌套不超过 4 层", sorted(name for name, n in functions() if nesting(n) > 4), [])
check("不用别的模块的下划线私有名", {m: sorted(private_uses(m)) for m in files if private_uses(m)}, {})
check("不许吞掉异常不吭声", {m: swallowed(m) for m in files if swallowed(m)}, {})
check("每个文件开头都说清自己管什么", sorted(m for m, tree in trees.items() if tree.body and not ast.get_docstring(tree)), [])
readme = (SRC.parent / "README.md").read_text()
check("每个文件在 README 的表里有归属", sorted(p.name for p in files.values()
                                      if p.name != "__init__.py" and p.name not in readme), [])

before = set(threading.enumerate())
import agent.graph  # noqa: E402,F401
import agent.api  # noqa: E402,F401
import agent.warden  # noqa: E402,F401
import urllib.request  # noqa: E402
check("import graph / api / warden 不起线程", set(threading.enumerate()) - before, set())
check("没有改全局网络库", urllib.request._opener, None)
print("失败", BAD, flush=True)
os._exit(bool(BAD))
