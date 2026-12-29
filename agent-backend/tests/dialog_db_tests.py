#!/usr/bin/env python3
"""主对话与子对话一来一回的全流程：补话、续单。真的图和真的库，模型是脚本。由 tests/run_db.sh 调用，只许对一次性库跑。"""
import faulthandler
import os
import pathlib
import sys
import threading
import time

faulthandler.dump_traceback_later(150, exit=True)
DSN = os.environ["TEST_DATABASE_URL"]
assert "127.0.0.1" in DSN, "只许对着本地一次性库跑"
os.environ.update(DATABASE_URL=DSN, AGENT_LOOP_EVENTS_FILE=os.devnull, HOME_API_URL="http://127.0.0.1:9", EDGE_URL="http://127.0.0.1:9")
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from langchain_core.tools import tool  # noqa: E402
from langgraph.types import interrupt  # noqa: E402

from agent import child_reports, db, dispatch, engines, spawning, subagents, task_progress, tasks  # noqa: E402
from agent.tools import dispatching as T  # noqa: E402
from lg_fake import FakeServer  # noqa: E402

BAD = 0
subagents.CHILD_POLL_S = 0.05
archived = {}
subagents.home_client.archive = lambda path, content: archived.__setitem__(path, content)


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


def q(sql, *a):
    with db.connect(autocommit=True) as c:
        cur = c.execute(sql, a)
        return cur.fetchall() if cur.description else None


def until(what, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        got = what()
        if got:
            return got
        time.sleep(0.05)
    return None


ran = []
gate = threading.Event()


@tool
def work(x: str) -> str:
    """干一步活，要等放行。"""
    ran.append(x)
    gate.wait(20)
    return f"做了 {x}"


@tool
def risky(x: str) -> str:
    """要主人批准的事。"""
    answer = interrupt({"type": "approval_request", "content": x})
    if answer.get("decision") != "approve":
        return "没批"
    ran.append("risky " + x)
    return "批了，做了"


class Ctx:
    """假装在主对话的某一轮里调工具。"""
    def __init__(self, tid, batch="b", chain=0):
        self.now = tid, batch, chain

    def __enter__(self):
        rc = T.runctx
        self.old = rc.thread_id, rc.turn_ref
        rc.thread_id, rc.turn_ref = (lambda: self.now[0]), (lambda: self.now[1:])

    def __exit__(self, *_a):
        T.runctx.thread_id, T.runctx.turn_ref = self.old


raw = lambda t: getattr(t.func, "__wrapped__", t.func)  # noqa: E731  不走审批闸门
status = lambda sid: q("select status from subconversations where id=%s", sid)[0][0]  # noqa: E731
result = lambda sid: q("select result_summary from subconversations where id=%s", sid)[0][0]  # noqa: E731
newest = lambda: q("select id from subconversations order by created_at desc limit 1")[0][0]  # noqa: E731
ended = lambda sid: until(lambda: status(sid) != "running") and status(sid)  # noqa: E731
spawning._pick_agent = lambda task: ("", "default")
labels = lambda sid: [s["label"] for s in task_progress.task_progress(sid)["steps"]]  # noqa: E731


def spawn(parent, task, reply="none", batch="b"):
    with Ctx(parent, batch):
        out = raw(T.spawn_subconversation)(task=task, title=task[:10], reply=reply)
    assert out.startswith("已派出"), out
    return newest()


def text_of(m): return m.content if isinstance(m.content, str) else str(m.content)


def reply(messages):
    """脚本模型：做一步活，然后把这条线程上所有「任务 / 补充」都复述出来当汇报。"""
    humans = [text_of(m) for m in messages if m.type == "human"]
    last = messages[-1]
    if last.type == "human" and "要批" in humans[-1]:
        return [("risky", {"x": "删东西"})]
    if last.type == "human" and "任务：" in humans[-1]:
        return [("work", {"x": str(len(humans))})]
    return "汇报：" + " || ".join(humans)


for n, engine in enumerate(engines.ENGINES.values()):
    P, engines.ACTIVE = f"P{n}", engine.name
    q("insert into conversations (thread_id, kind, title) values (%s,'side','派活的')", P)
    server = FakeServer(engine, reply, [work, risky])
    tag = engine.name + "："

    # ---- 补话
    gate.clear()
    ran.clear()
    sid = spawn(P, "写三行")
    until(lambda: ran)
    with Ctx(P):
        said = raw(T.message_subconversation)(sub_id=sid, text="改成五行")
    with Ctx("别人"):
        foreign = raw(T.message_subconversation)(sub_id=sid, text="x")
    check(tag + "补话：收下，别的对话补不了", (said.startswith("已补给"), foreign.startswith("没有补上")), (True, True))
    time.sleep(0.2)
    check(tag + "补话：不打断正在跑的这一回合", (len(server.runs[q('select child_thread_id from subconversations where id=%s', sid)[0][0]]), status(sid)), (1, "running"))
    gate.set()
    check(tag + "补话：做完手头的再带着它做一回合，才算结束", (ended(sid), "改成五行" in result(sid), ran), ("done", True, ["1"]))
    check(tag + "补话：面板的步骤里看得到", "主对话补充了要求：改成五行" in labels(sid))
    check(tag + "补话：存档是最后那份", ["改成五行" in v for k, v in archived.items() if q('select child_thread_id from subconversations where id=%s', sid)[0][0] in k], [True])
    with Ctx(P):
        late = raw(T.message_subconversation)(sub_id=sid, text="太晚了")
    check(tag + "补话：已结束的不收，指去续单", ("continue_subconversation" in late, q("select count(*) from dispatch_mail where body='太晚了'")), (True, [(0,)]))

    # ---- 续单
    thread = q("select child_thread_id from subconversations where id=%s", sid)[0][0]
    with Ctx(P, "b2"):
        out = raw(T.continue_subconversation)(sub_id=sid, task="再加标题", title="加标题", reply="none")
    nxt = newest()
    check(tag + "续单：新的一张任务卡，同一条线程", (out.startswith("已派出"), nxt != sid, q("select child_thread_id from subconversations where id=%s", nxt)[0][0]), (True, True, thread))
    check(tag + "续单：之前的上下文都在", (ended(nxt), "写三行" in result(nxt) and "再加标题" in result(nxt)), ("done", True))
    check(tag + "续单：新旧两张卡的步骤不串", (any("再加标题" in s for s in labels(sid)), any("写三行" in s for s in labels(nxt)), any("再加标题" in s for s in labels(nxt))), (False, False, True))
    gate.clear()
    with Ctx(P, "b3"):
        one = raw(T.continue_subconversation)(sub_id=sid, task="甲", title="甲")
        again = raw(T.continue_subconversation)(sub_id=sid, task="甲", title="甲")
        first = newest()
        two = raw(T.continue_subconversation)(sub_id=sid, task="乙", title="乙", reply="none")
        second = newest()
        busy = raw(T.continue_subconversation)(sub_id=first, task="丙", title="丙")
        ghost = raw(T.continue_subconversation)(sub_id="sub-none", task="丁", title="丁")
    check(tag + "续单：重复的合并，还在跑的和不存在的不派", (one[:3], "已合并" in again, two[:3], "message_subconversation" in busy, "没有派过" in ghost), ("已派出", True, "已派出", True, True))
    until(lambda: tasks.list_tasks(P) and next(t for t in tasks.list_tasks(P) if t["id"] == second)["progress"].startswith("排队中"))
    with Ctx(P):
        raw(T.message_subconversation)(sub_id=second, text="乙要用红字")
    gate.set()
    check(tag + "续单：同一条线程排队，排队时补的话开工就读到", (ended(first), ended(second), "乙要用红字" in result(second), "乙要用红字" in result(first)), ("done", "done", True, False))
    check(tag + "续单：resume 档照旧写卡并唤醒", until(lambda: sum(t == P for t, _k, _o in server.posted) == 2))

    # ---- 停在审批卡上：补话不冲掉卡；叫停后还能接着派
    sid = spawn(P, "要批的事")
    card = until(lambda: (task_progress.task_progress(sid) or {}).get("approval"))
    with Ctx(P):
        raw(T.message_subconversation)(sub_id=sid, text="顺便记日期")
    time.sleep(0.3)
    check(tag + "停着等批准时补话：卡还在", (task_progress.task_progress(sid)["approval"], status(sid)), (card, "running"))
    check(tag + "批准照旧直达", tasks.decide_task(sid, card["interrupt_id"], "approve")[1], 200)
    check(tag + "批完那一回合之后读到补的话", (ended(sid), "顺便记日期" in result(sid), "risky 删东西" in ran), ("done", True, True))
    sid = spawn(P, "要批的事二")
    until(lambda: (task_progress.task_progress(sid) or {}).get("approval"))
    ran.clear()
    with Ctx(P):
        raw(T.message_subconversation)(sub_id=sid, text="没用上的话")
        raw(T.stop_subconversation)(sub_id=sid)
    check(tag + "叫停：照旧算叫停，并说明补的话没用上", (ended(sid), result(sid)), ("cancelled", "子对话被主人叫停。" + dispatch.AMEND_MISSED))
    with Ctx(P, "b5"):
        out = raw(T.continue_subconversation)(sub_id=sid, task="换个安全做法", title="换做法", reply="none")
    nxt = newest()
    check(tag + "叫停时挂着审批卡的，也能接着派，原来那步没有执行", (out[:3], ended(nxt), any("risky" in r for r in ran)), ("已派出", "done", False))

print("失败", BAD, flush=True)
os._exit(bool(BAD))
