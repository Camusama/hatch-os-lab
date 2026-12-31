#!/usr/bin/env python3
"""批准的范围：只这一次 / 本对话内 / 以后都允许。真的库、真的图、真的执行层和 sentinel 批文代码，只有模型和 VM 是替身。
由 tests/run_db.sh 调用，只许对一次性库跑。"""
import faulthandler
import json
import os
import pathlib
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

faulthandler.dump_traceback_later(60, exit=True)
DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
os.environ.update(DATABASE_URL=DSN, SENTINEL_PG_DSN=DSN, AGENT_LOOP_EVENTS_FILE=os.devnull)
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "agent-backend/src"), str(ROOT / "services/sentinel")]
_makedirs = os.makedirs
os.makedirs = lambda p, *a, **k: None if str(p).startswith("/state") else _makedirs(p, *a, **k)
import approval_store  # noqa: E402  sentinel 那一份
os.makedirs = _makedirs
from langchain_core.messages import AIMessage  # noqa: E402
from langchain_core.tools import tool  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402
from langgraph.prebuilt import ToolNode, create_react_agent  # noqa: E402
from langgraph.types import Command  # noqa: E402
from lg_fake import Scripted  # noqa: E402

from agent.common import db
from agent.compute import vmops, vmprovider
from agent.policy import deny_ledger
from agent.policy import approval, card_rules  # noqa: E402
from agent.threads import conversations  # noqa: E402
from agent.tools import spec  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with db.connect(autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


ran = []   # 真正执行了的 (在哪, 命令)


def sentinel_allows(env, cmd):
    """sentinel 那道关：和线上一样在 ask 档下独立再查一次批文。"""
    digest = approval.digest(approval.action_content("sandbox_exec", {"cmd": cmd}, env))
    if hasattr(approval_store, "command_approved"):   # 改之前的写法
        return approval_store.command_approved(digest)
    from agent.common import runctx
    return approval_store.spend_command(runctx.approval_id(), digest)


class VM(vmprovider.VMProvider):
    def __init__(self, name):
        self.name = name

    def exec(self, cell, cmd, session=None, timeout=15):
        if self.name == "local" and not sentinel_allows("main", cmd):
            return {"error": "sentinel 拦下了"}
        ran.append((self.name, cmd))
        return {"exit": 0, "output": "ok", "ms": 1}


vmprovider.get_provider = lambda: VM("local")
vmprovider.compute_target = lambda env: (VM("host"), "host")


@tool
@spec.declare(lambda env, **_: "host" if env == "host" else "write",
              content=lambda command, env, **_: approval.action_content("sandbox_exec", {"cmd": command}, env))
def run(command: str, env: str = "main") -> str:
    """跑命令"""
    return json.dumps(vmops.execute(env, command, None), ensure_ascii=False)


spec.arm([run])
q("update approval_levels set level='ask' where subject='default'")
q("insert into conversations (thread_id, kind, title) values ('甲','side','甲'), ('乙','side','乙')")
q("insert into subconversations (id, parent_thread_id, child_thread_id, task, status) values ('kid','甲','甲的任务','x','running')")


class Turn:
    """一条对话里说一句话：模型照着调几次命令。"""

    def __init__(self, thread, *commands, env="main", sub=""):
        deny_ledger.reset(thread)
        calls = [("run", {"command": c, "env": env}) for c in commands]
        self.app = create_react_agent(Scripted(reply=lambda ms: "完" if ms[-1].type == "tool" else calls),
                                      tools=ToolNode([run]), checkpointer=MemorySaver())
        self.cfg = {"configurable": {"thread_id": thread, "subconversation_id": sub}}
        self.before = len(ran)
        self.app.invoke({"messages": [("user", "go")]}, self.cfg)

    def cards(self):
        return self.app.get_state(self.cfg).interrupts

    def approve(self, scope="once", card=None):
        card = card or self.cards()[0]
        self.app.invoke(Command(resume={card.id: {"decision": "approve", "hash": card.value["hash"], "scope": scope}}), self.cfg)
        return self

    def ran(self):
        return [c for _w, c in ran[self.before:]]


# ---- 只这一次：三处检查（闸门、执行层、sentinel）只放过这一次，也不会自己拦自己
t = Turn("甲", "date")
check("先弹卡，批准前没有执行", (len(t.cards()), t.ran()), (1, []))
check("只这一次：批了就真的跑一次，两道关不互相拦", (t.approve().ran(), t.cards()), (["date"], ()))
t = Turn("甲", "date")
check("只这一次：同一条对话再跑同一条，重新问", (len(t.cards()), t.ran()), (1, []))
check("只这一次：别的对话也重新问", (len(Turn("乙", "date").cards()), len(ran)), (1, 1))
if hasattr(approval_store, "command_approved"):
    print("失败", BAD, "（改之前的代码，到此为止）", flush=True)
    os._exit(1)

from agent.common import runctx
from agent.policy import grants  # noqa: E402
t = Turn("甲", "id", "id")
check("一次要跑两遍同一条：两张卡，各批各的", len(t.cards()), 2)
t.approve()
check("批了一张只跑一遍，另一张还在等", (t.ran(), len(t.cards())), (["id"], 1))
check("都批了，正好两遍", t.approve().ran(), ["id", "id"])
row = q("select id, cmd_sha256, spent from approved_commands where scope='once' order by id desc limit 1")[0]
check("两道关各核销一次", sorted(row[2]), ["executor", "sentinel"])
with db.connect() as c:
    check("用过的再拿来：执行层不认", grants.spend(c, row[0], row[1], "executor"), False)
check("用过的再拿来：sentinel 不认", approval_store.spend_command(row[0], row[1]), False)
with db.connect() as c:
    fresh = grants.give(c, "f" * 64, action="run", content="x", scope="once", conversation="甲", place="sandbox", ask_key="k1")
    check("同一次询问从头重跑，拿到的是同一条，不会多出一次", grants.give(
        c, "f" * 64, action="run", content="x", scope="once", conversation="甲", place="sandbox", ask_key="k1"), fresh)
    check("复现：两道关若共用一次核销，第二道就把自己人拦了",
          [grants.spend(c, fresh, "f" * 64, "同一道") for _ in range(2)], [True, False])
check("内容对不上不认", approval_store.spend_command(fresh, "e" * 64), False)
gate_open = threading.Barrier(8)


def at_once(_):
    gate_open.wait()
    return approval_store.spend_command(fresh, "f" * 64)


with ThreadPoolExecutor(8) as pool:
    check("八个同时核销，只成一个", sum(pool.map(at_once, range(8))), 1)
q("update approved_commands set spent='{}', expires_at=now() - interval '1 second' where id=%s", fresh)
check("过期的不认", approval_store.spend_command(fresh, "f" * 64), False)
check("没有批文编号的不认", approval_store.spend_command(None, "f" * 64), False)

# ---- 本对话内
Turn("甲", "ls").approve("thread")
check("本对话内：同一条对话不再问，直接跑", (Turn("甲", "ls").cards(), ran[-1]), ((), ("local", "ls")))
check("本对话内：它派出去的任务也算这条对话", Turn("甲的任务", "ls", sub="kid").ran(), ["ls"])
check("本对话内：别的对话照样问", (len(Turn("乙", "ls").cards()), Turn("乙", "ls").ran()), (1, []))
check("本对话内：内容差一个字重新问", len(Turn("甲", "ls ").cards()), 1)
Turn("甲的任务", "whoami", sub="kid").approve("thread")
check("在任务的卡上选本对话内：派它的对话也不再问", Turn("甲", "whoami").ran(), ["whoami"])

# ---- 以后都允许、撤销
Turn("甲", "uname").approve("always")
check("以后都允许：别的对话也不问", Turn("乙", "uname").ran(), ["uname"])
item = next(x for x in grants.listing() if x["scope"] == "always")
check("设置页列得出来：是什么、在哪跑", (item["content"], item["place"], item["action"]), ("[env=main] uname", "sandbox", "run"))
check("一次性的不列", {x["scope"] for x in grants.listing()}, {"always", "thread"})
check("撤销", (grants.revoke(item["id"]), grants.revoke(item["id"])), (True, False))
check("撤销即时生效：下一次就问，列表里也没了", (len(Turn("乙", "uname").cards()), [x["id"] for x in grants.listing() if x["id"] == item["id"]]), (1, []))
check("撤销之后，拿着旧编号去 sentinel 也不认", approval_store.spend_command(item["id"], approval.digest("[env=main] uname")), False)

# ---- 本地电脑端
t = Turn("甲", "sw_vers", env="host")
check("本地电脑：只给前两种", [o["scope"] for o in t.cards()[0].value["options"]], ["once", "thread"])
t.approve("always")
check("本地电脑：硬塞「以后都允许」也只算这一次", (t.ran(), len(Turn("甲", "sw_vers", env="host").cards())), (["sw_vers"], 1))
try:
    q("insert into approved_commands (cmd_sha256, scope, place) values ('x','always','host')")
    check("库里也不收本地电脑的长期放行", False)
except Exception as exc:
    check("库里也不收本地电脑的长期放行", "approved_commands_host" in str(exc))
Turn("甲", "sw_vers", env="host").approve("thread")
check("本地电脑：本对话内不再问，沙箱那边不算批过", (Turn("甲", "sw_vers", env="host").ran(), len(Turn("甲", "sw_vers").cards())), (["sw_vers"], 1))

# ---- 卡上写的
v = Turn("甲", "pwd").cards()[0].value
check("沙箱卡：在哪跑、谁发起、三个选项", (v["where"], v["origin"], [o["scope"] for o in v["options"]]),
      ("sandbox", {"kind": "conversation", "title": "甲"}, ["once", "thread", "always"]))
life = lambda v: round((card_rules.when(v["expires_at"]) - card_rules.when(v["requested_at"])).total_seconds() / 3600)  # noqa: E731
q("insert into agent_tasks (id, kind, conversation_id, title) values ('kid','subconversation','甲','查时间')")
k = Turn("甲的任务", "pwd", sub="kid").cards()[0].value
check("任务的卡写明是哪个任务；期限和它最长等的时间一样", (k["origin"], life(v), life(k)), ({"kind": "task", "id": "kid", "title": "查时间"}, 24, 72))

# ---- 整条链走 HTTP：编排层 → 真的 edge → 真的 sentinel → 沙箱（替身）。批文编号要一路带到
import importlib.util  # noqa: E402
import time  # noqa: E402
from http.server import ThreadingHTTPServer  # noqa: E402

from agent.clients import edge_client  # noqa: E402


def load(service):
    for name in ("httpjson", "transport", "upstream", "peer_session"):
        sys.modules.pop(name, None)
    sys.path.insert(0, str(ROOT / "services" / service))
    found = importlib.util.spec_from_file_location(f"{service}_app", ROOT / "services" / service / "app.py")
    module = importlib.util.module_from_spec(found)
    found.loader.exec_module(module)
    sys.path.pop(0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), module.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return module, f"http://127.0.0.1:{server.server_port}"


os.environ.update(SENTINEL_TOKEN_EDGE="e", MAIN_AGENT_TOKEN="m")
sentinel, sentinel_url = load("sentinel")
edge, os.environ["EDGE_URL"] = load("edge")
trail = []
sentinel.audit, sentinel.from_sandbox = trail.append, lambda ip: False
sentinel.policy_store.refresh()
boxed = []
sentinel.forward.call_sandbox = lambda url, p: boxed.append(p["cmd"]) or (200, {"exit": 0, "output": "ok", "ms": 1})
sys.modules[edge.ask_sentinel.__module__].SENTINEL = edge.ask_sentinel.__globals__["SENTINEL"] = sentinel_url


class Chain(VM):
    def exec(self, cell, cmd, session=None, timeout=15):
        r = edge_client.request("/sandbox/exec", {"cmd": cmd, "timeout": timeout}, main_agent=True)
        if "error" not in r:
            ran.append(("chain", cmd))
        return r


vmprovider.get_provider = lambda: Chain("local")
check("这时 sentinel 自己也按「都先问」", sentinel.policy_store.caller_level("main-agent"), "ask")
t = Turn("乙", "hostname")
check("全链路只这一次：批了就跑一次，三处都过", (t.approve().ran(), boxed, trail[-1]["verdict"]), (["hostname"], ["hostname"], "ALLOW"))
check("两道关各核销一次", sorted(q("select spent from approved_commands where content like '%%hostname' order by id desc limit 1")[0][0]), ["executor", "sentinel"])
used = q("select id from approved_commands where content like '%%hostname' order by id desc limit 1")[0][0]
runctx.use_approval(used)
r = edge_client.request("/sandbox/exec", {"cmd": "hostname"}, main_agent=True)
check("拿用过的编号再来：sentinel 拦下，没有执行", ("level_ask_unapproved" in r["error"], boxed), (True, ["hostname"]))
runctx.use_approval(None)
check("不带编号：拦下", "level_ask_unapproved" in edge_client.request("/sandbox/exec", {"cmd": "hostname"}, main_agent=True)["error"])
Turn("乙", "uptime").approve("thread")
check("全链路本对话内：第二次不问，照样过 sentinel", (Turn("乙", "uptime").ran(), boxed[-2:]), (["uptime"], ["uptime", "uptime"]))
standing = next(x for x in grants.listing() if x["content"].endswith("uptime"))
runctx.use_approval(standing["id"]), grants.revoke(standing["id"])
check("撤销之后 sentinel 马上不认", "level_ask_unapproved" in edge_client.request("/sandbox/exec", {"cmd": "uptime"}, main_agent=True)["error"])
runctx.use_approval(None)

# ---- 旧数据、删对话
q("delete from schema_migrations where name='0008_approval_scope.sql'")
Turn("乙", "arch").approve("thread")
conversations.lg_client.request = lambda *a, **k: {}
q("update subconversations set status='done'")
conversations.delete_conversation("甲")
check("删对话：它名下的批准一起删，别的对话的不动", q("select distinct thread_id from approved_commands where thread_id is not null"), [("乙",)])
print("失败", BAD, flush=True)
os._exit(bool(BAD))
