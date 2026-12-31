#!/usr/bin/env python3
"""要真库才测得出来的：任务登记的映射与删除竞争、VM 授权与审计。由 tests/run_db.sh 调用，只许对一次性库跑。"""
import faulthandler
import json
import os
import pathlib
import sys
import threading
import time

faulthandler.dump_traceback_later(60, exit=True)   # 卡住就报在哪，不无限等
DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
os.environ.update(DATABASE_URL=DSN, SUBAGENT_BASE_URL="http://127.0.0.1:9", AGENT_LOOP_EVENTS_FILE=os.devnull)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from agent.api import arch_status
from agent.background import routines
from agent.clients import lg_client
from agent.common import db, runctx, schema
from agent.compute import computes, forks, vmops, vmprovider
from agent.policy import grants
from agent.policy import approval  # noqa: E402
from agent.subagents import child_reports, mailbox, subconversations
from agent.threads import conversations, maintenance, tasks  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with db.connect(autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


check("迁移跑完，版本对得上", schema.missing(), [])
q("insert into conversations (thread_id, kind, title) values ('m','main','主对话'), ('s','side','侧聊 1')")


def sub(sid, parent="s"):
    q("insert into subconversations (id, parent_thread_id, child_thread_id, task, status, progress, provenance) "
      "values (%s,%s,%s,'算数','running',null,'{\"title\": \"算\"}')", sid, parent, "c-" + sid)


def mirror(sid, waiting=False, **cols):
    with db.connect() as c:
        if cols:
            c.execute("update subconversations set " + ", ".join(f"{k}=%s" for k in cols) + " where id=%s", (*cols.values(), sid))
        tasks.mirror(c, sid, waiting)


# ---- 映射
sub("a")
mirror("a")
mirror("a", progress="第 1 步")
mirror("a", waiting=True, progress="等你审批")
mirror("a", waiting=True, progress="等你审批")
mirror("a", status="done", result_summary="42")
check("每次状态变化记一条，重复的不记", [e["status"] for e in tasks.task_events("a")],
      ["queued", "working", "waiting_user", "done"])
before = q("select count(*), max(updated_at) from agent_tasks")
for _ in range(3):
    got = tasks.list_tasks("s")
check("读列表拿得到结果", [(t["status"], t["title"], t["result"]) for t in got], [("done", "算", "42")])
check("读列表不写库", q("select count(*), max(updated_at) from agent_tasks"), before)
check("子对话里登记的工具任务不留孤儿行", (tasks.task_start("peer", "x", "c-a"), q("select count(*) from agent_tasks where kind='peer'")), ("", [(0,)]))

# ---- 删除时有人正在写进度：删干净，不会写回来（2026-12-28 界面上实测到过）
for i in range(12):
    tid = f"race{i}"
    q("insert into conversations (thread_id, kind, title) values (%s,'side','竞争')", tid)
    sub(f"r{i}", tid)
    mirror(f"r{i}", progress="第 1 步")
    stop = threading.Event()

    def writer(sid=f"r{i}"):
        n = 0
        while not stop.is_set():
            n += 1
            try:
                mirror(sid, progress=f"第 {n} 步", status="done" if n > 3 else "running")
            except Exception as exc:
                print("写入方报错", exc)

    ts = [threading.Thread(target=writer, daemon=True) for _ in range(2)]
    [t.start() for t in ts]
    time.sleep(0.02 * (i % 4))
    conversations.delete_conversation(tid)
    time.sleep(0.03)
    stop.set()
    [t.join() for t in ts]
check("边写边删 12 次：没有残留任务", q("select count(*) from agent_tasks where conversation_id like 'race%%'"), [(0,)])
check("也没有悬空的事件", q("select count(*) from agent_task_events where task_id not in (select id from agent_tasks)"), [(0,)])
try:
    conversations.delete_conversation("m")
    check("主对话不可删", False)
except conversations.MainNotDeletable:
    check("主对话不可删", True)
q("insert into checkpoints (thread_id, checkpoint_ns, checkpoint_id, checkpoint, metadata) values ('loose','','1','{}','{}'), ('c-a','','1','{}','{}')")
check("没有登记的残留线程能删，子对话的不能单独删",
      (conversations.delete_conversation("loose"), conversations.delete_conversation("c-a")), (True, False))
q("update subconversations set status='cancelled' where id like 'r%%'")
q("insert into loop_events (thread_id, kind) values ('race0','child_finished'), ('c-r0','run_finished'), ('c-a','run_finished')")
forgot = []
conversations._forget_thread = forgot.append
for (sid,) in q("select id from subconversations where id like 'r%%'"):
    conversations.drop_leftover(sid)
conversations.drop_leftover("a")
with db.connect(autocommit=True) as c:
    check("被叫停的收尾后不留孤儿，在用的不动", (maintenance.inventory(c)["orphan_subs"], q("select id from subconversations")), ([], [("a",)]))

check("收尾时记给已删对话的事件也清掉，编排服务里的登记一起清",
      (q("select thread_id from loop_events where thread_id in ('race0','c-r0','c-a')"), {"race0", "c-r0"} <= set(forgot), "c-a" in forgot),
      ([("c-a",)], True, False))
q("insert into conversations (thread_id, kind, title) values ('z','side','有结束的子对话')")
sub("z1", "z")
mirror("z1", status="done")
forgot.clear()
conversations.delete_conversation("z")
check("删对话：已结束的子对话在编排服务里的登记也清", sorted(forgot), ["c-z1", "z"])

# ---- 回报三档：poll 只留未读汇报，none 什么都不送，resume 照旧写卡唤醒
q("insert into conversations (thread_id, kind, title) values ('p','side','派活的')")
calls = []


def fake_post(path, obj, timeout=600):
    calls.append((path.rsplit("/", 1)[1], obj))
    return {"run_id": "run-1"}


lg_client.post = fake_post
lg_client.get = lambda path, timeout=30: {"status": "success"} if "/runs/" in path else [] if "/runs" in path else {}


def child(sid, reply="resume", batch="b1", parent="p", wake=True, status="running", thread=None):
    with db.connect() as c:
        subconversations.register(c, sid, parent=parent, child_thread=thread or "t-" + sid, agent=None, task="算 " + sid,
                                  reply=reply, wake=wake and reply == "resume", level="full",
                                  provenance={"batch": batch, "chain": 0, "title": "算"}, sandbox_env=None)
        subconversations.update(c, sid, progress="已启动")


def settle(sid, result="391"):
    with db.connect() as c:
        subconversations.update(c, sid, status="done", result_summary=result)
    child_reports.deliver(sid, "p", "", "算", "done", result, "t-" + sid)


rev = lambda: q("select rev from conversations where thread_id='p'")[0][0]  # noqa: E731
for sid, reply in (("k1", "resume"), ("k2", "poll"), ("k3", "none")):
    child(sid, reply)
settle("k2")
settle("k3")
check("poll、none：不写卡、不唤醒、不动对话", (calls, rev()), ([], 0))
check("poll、none：面板照常显示终态和结果", [(t["id"], t["status"], t["result"]) for t in tasks.list_tasks("p")][:2],
      [("k3", "done", "391"), ("k2", "done", "391")])
check("只有 poll 留下未读汇报", q("select sub_id, kind, read_at is null from dispatch_mail"), [("k2", "report", True)])
settle("k1", "1")
check("同批的 resume 照旧：写一张卡、唤醒一次，不受另外两档牵连", ([p for p, _o in calls], "k2" in str(calls), rev()),
      (["state", "runs"], False, 2))
check("查看工具：poll 那份标着未读，none 的不算", [(r[0], r[-1]) for r in subconversations.recent("p")],
      [("k3", False), ("k2", True), ("k1", False)])
check("别的对话取不到", mailbox.take_reports("s"), [])
check("取走一次就是已读", (mailbox.take_reports("p"), mailbox.take_reports("p")), ([("k2", "算 k2", "done", "391")], []))
child("k4", "poll")
settle("k4")
mailbox.mark_reports_read(["k4"])
check("用查看工具读过，开口时不再附", mailbox.take_reports("p"), [])
child("k5", "poll")
settle("k5")
for i in range(11):
    child(f"n{i}", "none")
    settle(f"n{i}")
check("更早的未读汇报也列得出来", ("k5" in [r[0] for r in subconversations.recent("p")], len(subconversations.recent("p"))), (True, 11))
child("k6", "poll")
with db.connect() as c:
    subconversations.require_wake(c, "k6")
calls.clear()
settle("k6")
check("重复派发合并时后一次要回报：改成 resume", [p for p, _o in calls], ["state", "runs"])
conversations.delete_conversation("p")
check("删对话：信也跟着删", q("select count(*) from dispatch_mail"), [(0,)])

# ---- VM 授权与审计
ran = []


class Fake(vmprovider.VMProvider):
    name = "fake"

    def exec(self, cell, cmd, session=None, timeout=15):
        ran.append((cell, cmd))
        return {"exit": 0, "output": "ok"}


vmprovider.get_provider = lambda: Fake()
last = lambda: q("select action, backend, level, verdict, reason from vm_audit order by id desc limit 1")[0]  # noqa: E731
check("默认等级放行，并留下审计", (vmops.execute("main", "ls", None)["output"], last()), ("ok", ("sandbox_exec", "fake", "approve-for-me", "allow", "level")))
q("update approval_levels set level='ask' where subject='default'")
check("ask 没批过：不执行，审计记下", ("error" in vmops.execute("main", "rm x", None), last()[2:], len(ran)), (True, ("ask", "ask", "needs_approval"), 1))


def approve(content, place="sandbox"):
    """当作主人批过「本对话内」，闸门已经放行，批文编号交到了 runctx。"""
    with db.connect() as c:
        runctx.use_approval(grants.give(c, approval.digest(content), action="x", content=content, scope="thread", conversation="s", place=place, ask_key="k"))


approve("[env=main] rm x")
check("批过：执行", vmops.execute("main", "rm x", None).get("output"), "ok")
q("insert into approval_levels values ('caller:main-agent','sealed')")
check("封住：只读的也不许", "error" in vmops.skills() and last()[4] == "sealed")
q("delete from approval_levels where subject='caller:main-agent'")
q("update approval_levels set level='approve-for-me' where subject='default'")
q("delete from grants where target='sandbox_exec'")
check("不在范围内：不执行", ("error" in vmops.execute("main", "ls", None), last()[4], len(ran)), (True, "scope", 2))
q("insert into grants (caller, action, target) values ('main-agent','allowed_action','sandbox_exec')")
q("alter table vm_audit rename to vm_audit_x")
check("审计写不进去：不执行", ("error" in vmops.execute("main", "ls", None), len(ran)), (True, 2))
q("alter table vm_audit_x rename to vm_audit")
check("不存在的副本：不执行", ("error" in vmops.execute("fork-00000000", "ls", None), len(ran)), (True, 2))

# ---- 算力端：按对话选、单独授权、审计写明在哪一端
vmprovider._host.missing = lambda: ''   # CI 不在 Mac 上
q("insert into conversations (thread_id, kind, title) values ('k','side','换端的'), ('k2','side','没换的')")
real_tid, real_sub = runctx.thread_id, runctx.sub_id
here = lambda tid, sid="": (setattr(runctx, "thread_id", lambda: tid), setattr(runctx, "sub_id", lambda: sid))  # noqa: E731
now = lambda tid, sid="": (here(tid, sid), computes.current())[1]  # noqa: E731
check("默认是沙箱", now("k"), "sandbox")
computes.switch("k", "host")
check("切换只影响这条对话", (now("k"), now("k2")), ("host", "sandbox"))
with db.connect() as c:
    check("面板读到的也一样；不是界面上的对话没有", (computes.of_thread(c, "k"), computes.of_thread(c, "k2"), computes.of_thread(c, "nope")), ("host", "sandbox", None))
sub("kid", "k")
q("update subconversations set provenance='{\"compute\": \"host\"}' where id='kid'")
computes.switch("k", "sandbox")
check("派出去的任务按派出时的端，主对话再切不影响它", (now("c-kid", "kid"), subconversations.agent_and_env("kid")[1], now("k")), ("host", "host", "sandbox"))
# 面板的最近命令也按对话：A 在本地、B 在沙箱，各看各的；派出去的任务算在派它的那条里
for t, target, cmd, sid in (("k", "host", "甲在本地", None), ("c-kid", "host", "甲派的任务", "kid"), ("k2", "vm", "乙在沙箱", None),
                            ("c-kid", "host", "同一个队友替别的对话跑的", "别人的任务")):
    q("insert into loop_events (thread_id, kind, payload) values (%s, 'touched', %s)", t,
      json.dumps({"target": target, "op": "exec", "detail": cmd, "sub_id": sid}))
seen = lambda t: {k: [x["detail"] for x in arch_status._activity(t)[k]] for k in ("vm", "host")}  # noqa: E731
check("最近命令：甲只看到自己和它派的任务", seen("k"), {"vm": [], "host": ["甲派的任务", "甲在本地"]})
check("最近命令：乙只看到自己的", seen("k2"), {"vm": ["乙在沙箱"], "host": []})
q("insert into conversations (thread_id, kind, title) values ('k3','side','新开的')")
check("别的对话切过之后，新对话仍从沙箱开始", (computes.switch("k", "host"), now("k3"), now("k2"))[1:], ("sandbox", "sandbox"))
computes.switch("k", "sandbox")
runctx.thread_id, runctx.sub_id = real_tid, real_sub
# 真连接器走一遍在 connector_db_tests.py；这里只看授权与审计
vmprovider._host.exec = lambda c, cmd, session=None, timeout=15: {"exit": 0, "output": "hi\n", "ms": 1}
n = len(ran)
for lvl in ("full", "approve-for-me", "ask"):
    q("update approval_levels set level=%s where subject='default'", lvl)
    check(f"本地电脑，{lvl} 档没批过：执行层自己也不执行，审计写明端", ("error" in vmops.execute("host", "echo hi", None), last()),
          (True, ("host_exec", "host", lvl, "ask", "needs_approval")))
approve("[env=main] echo hi")
check("沙箱那边批过的不算", "error" in vmops.execute("host", "echo hi", None))
approve("[env=host] echo hi", "host")
check("批过才跑，审计写明端", (vmops.execute("host", "echo hi", None)["output"], last(), q("select env from vm_audit order by id desc limit 1")),
      ("hi\n", ("host_exec", "host", "ask", "allow", "exempt"), [("host",)]))
q("update approval_levels set level='sealed' where subject='default'")
check("一律拒绝：批过也不跑", ("error" in vmops.execute("host", "echo hi", None), last()[3:]), (True, ("deny", "sealed")))
q("update approval_levels set level='approve-for-me' where subject='default'")
check("全程没有碰沙箱后端", len(ran), n)
computes.switch("k", "host")
conversations.delete_conversation("k")
check("删对话：选的端一起删", q("select count(*) from thread_compute where thread_id='k'"), [(0,)])

# ---- 定时任务的管理
q("update routines set next_due = now() + interval '5 hours', last_error='x' where name='daily-brief'")
for n in range(7):
    q("insert into loop_events (thread_id, kind, payload) values ('-', 'routine', %s)", json.dumps({"routine": "daily-brief", "outcome": "succeeded", "trigger": "schedule", "wrote": True, "summary": f"第{n}份"}))
q("insert into loop_events (thread_id, kind, payload) values ('-', 'routine', '{\"routine\": \"别的\", \"outcome\": \"failed\"}')")
one = lambda: next(r for r in routines.listing() if r["name"] == "daily-brief")  # noqa: E731
check("列表：名字、开着、最近五次从新到旧，不混别的任务", (one()["title"], one()["enabled"], [r["summary"] for r in one()["runs"]]), ("每日简报", True, [f"第{n}份" for n in (6, 5, 4, 3, 2)]))
hours = lambda: q("select round(extract(epoch from next_due - now()) / 3600) from routines where name='daily-brief'")[0][0]  # noqa: E731
check("暂停：不再到期，也没有下次时间", (routines.manage("daily-brief", "pause"), one()["enabled"], one()["next_due"]), (({"ok": True}, 200), False, None))
q("update routines set next_due = now() - interval '3 days'")
with db.connect() as c:
    check("暂停着就算过了点也不跑", routines.due(c), [])
check("暂停着不能立即运行，照实说", (routines.manage("daily-brief", "run")[1], routines.make_due_now("daily-brief")), (409, False))
check("恢复：早过了点的从现在重新数一个周期，不突然跑", (routines.manage("daily-brief", "resume")[1], one()["enabled"], hours()), (200, True, 24))
routines.manage("daily-brief", "resume")
q("update routines set next_due = now() + interval '5 hours'")
routines.manage("daily-brief", "resume")
check("本来就开着，再点恢复不改时间", hours(), 5)
with db.connect() as c:
    before_run = routines.due(c)
check("立即运行：马上到期，记着是手动点的", (before_run, routines.manage("daily-brief", "run")[1], routines._claim("daily-brief")[3]), ([], 200, "manual"))
check("正在跑：标出来，再点不重复启动", (one()["running"], routines.manage("daily-brief", "run")[1]), (True, 409))
check("没有的任务、乱写的动作", (routines.manage("没有", "run")[1], routines.manage("daily-brief", "delete")[1]), (404, 400))

# ---- 复制：登记、上限、清理
made = []


class Forky(Fake):
    local_resources = True
    parse_checkpoint = staticmethod(lambda raw: raw)
    fork_handle = staticmethod(lambda fid: "h:" + fid)
    fork = lambda self, cell, handle, ck="": made.append(handle)  # noqa: E731
    probe = lambda self, cell: {}  # noqa: E731
    destroy_fork = lambda self, handle: made.remove(handle)  # noqa: E731


vmprovider.get_provider = vmprovider.by_handle = lambda *_a: Forky()
out = forks.create("甲", "")
fid = made[0][2:]
check("建成并登记", (out.startswith("已建好独立沙箱"), q("select status, container from forks where id=%s", fid)), (True, [("running", "h:" + fid)]))
check("第二台到上限", ("denied" in (forks.precheck("") or "") or "上限" in forks.create("乙", ""), len(made)), (True, 1))
check("删掉", (forks.drop(fid).startswith("已删除"), made, q("select status from forks where id=%s", fid)), (True, [], [("dropped",)]))
Forky.fork = lambda self, cell, handle, ck="": (made.append(handle), 1 / 0)
check("建到一半失败：清理干净", ("已清理" in forks.create("丙", ""), made, q("select status from forks where name='丙'")), (True, [], [("failed",)]))
print("失败", BAD, flush=True)
os._exit(bool(BAD))
