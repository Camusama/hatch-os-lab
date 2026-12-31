#!/usr/bin/env python3
"""主对话与子对话一来一回的全流程：补话、续单、提问与答复。真的图和真的库，模型是脚本。由 tests/run_db.sh 调用，只许对一次性库跑。
参数是引擎名，不给就两个都跑。"""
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

from agent.common import db
from agent.nodes import engines
from agent.subagents import child_reports, dispatch, spawning, runner as subagents
from agent.threads import task_progress, tasks  # noqa: E402
from agent.tools import dispatching as T, registry  # noqa: E402,F401  装配时才套上前置检查与闸门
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


def asked_here(messages):
    return [text_of(m) for m in messages if m.type == "tool"]


def reply(messages):
    """脚本模型：做一步活，然后把这条线程上所有「任务 / 补充」都复述出来当汇报。"""
    humans = [text_of(m) for m in messages if m.type == "human"]
    last = messages[-1]
    if dispatch.ASK_PREFIX in humans[-1] or dispatch.WAKE_PREFIX in humans[-1] or dispatch.INBOX_PREFIX in humans[-1]:
        return "主对话：" + humans[-1]
    said = humans[-1].split("\n\n（")[0]   # 去掉系统附在任务后面的规矩
    if last.type == "human" and "要问三次" in said or last.type == "tool" and "要问三次" in said and len(asked_here(messages)) < 4:
        return [("ask_requester", {"question": f"第 {len(asked_here(messages)) + 1} 问"})]
    if last.type == "human" and "要问又要批" in said:
        return [("ask_requester", {"question": "哪种格式"}), ("risky", {"x": "两样"})]
    if last.type == "human" and "要问钱" in said:
        return [("ask_requester", {"question": "可以付款吗"})]
    if last.type == "human" and "要问" in said:
        return [("ask_requester", {"question": "哪种格式", "default": "表格"})]
    if last.type == "tool" and "要问" in said:
        return "汇报：" + " || ".join(humans) + " ## " + " / ".join(asked_here(messages))
    if last.type == "human" and "要批" in said:
        return [("risky", {"x": "删东西"})]
    if last.type == "human" and "任务：" in said:
        return [("work", {"x": str(len(humans))})]
    return "汇报：" + " || ".join(humans)


for n, engine in enumerate(e for e in engines.ENGINES.values() if e.name in (sys.argv[1:] or engines.ENGINES)):
    P, engines.ACTIVE = f"P{n}", engine.name
    q("insert into conversations (thread_id, kind, title) values (%s,'side','派活的')", P)
    server = FakeServer(engine, reply, [work, risky, T.ask_requester])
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

    # ---- 提问：停住 → 唤醒主对话 → 答复 → 下一回合带着答复做完
    to_parent = lambda: [o for t, k, o in server.posted if t == P and k == "run"]  # noqa: E731,B023
    said_to = lambda: [text_of(m) for m in server.graph.get_state(server.conf(P)).values["messages"]]  # noqa: E731,B023
    idle = lambda: until(lambda: all(r["status"] not in ("pending", "running") for r in server.runs.get(P, [])))  # noqa: E731,B023
    idle()
    woken, rev = len(to_parent()), q("select rev from conversations where thread_id=%s", P)[0][0]
    sid = spawn(P, "要问的事", "resume", batch="q1")
    until(lambda: len(to_parent()) > woken)
    until(lambda: any("哪种格式" in s and "表格" in s for s in said_to()))
    idle()
    check(tag + "提问：唤醒主对话一次，问题以系统材料到它眼前，还没有结果卡", (len(to_parent()), said_to()[-2].startswith(dispatch.ASK_PREFIX)), (woken + 1, True))
    until(lambda: next(t for t in tasks.list_tasks(P) if t["id"] == sid)["progress"] == "等主对话答复")
    card = next(t for t in tasks.list_tasks(P) if t["id"] == sid)
    prog = task_progress.task_progress(sid)
    check(tag + "提问：面板不说成「等你处理」，没有批准按钮", (card["status"], prog["approval"], prog["current"]), ("working", None, "停下等主对话答复"))
    ref = q("select ref from dispatch_mail where sub_id=%s and kind='question'", sid)[0][0]
    check(tag + "提问：不能从面板的批准口子答", tasks.decide_task(sid, ref, "approve")[1], 409)
    check(tag + "提问：答题那一轮结束后界面会重读", bool(until(lambda: q("select rev from conversations where thread_id=%s", P)[0][0] > rev)))
    with Ctx(P):
        listed = raw(T.check_subconversations)()
        raw(T.message_subconversation)(sub_id=sid, text="文件名用英文")
        wrong = raw(T.answer_subconversation)(sub_id="sub-none", answer="x")
    with Ctx("别人"):
        foreign = raw(T.answer_subconversation)(sub_id=sid, answer="x")
    check(tag + "提问：查看工具看得到它在等什么；别的对话答不了", ("停着等你答复" in listed and "哪种格式" in listed, wrong[:4], foreign[:4]), (True, "没有答复", "没有答复"))
    time.sleep(0.3)
    check(tag + "提问：没答就一直停着，也不重复唤醒", (status(sid), len(to_parent())), ("running", woken + 1))
    with Ctx(P):
        ok = raw(T.answer_subconversation)(sub_id=sid, answer="用 CSV")
        twice = raw(T.answer_subconversation)(sub_id=sid, answer="改 JSON")
    check(tag + "答复：收下，同一个问题只认一次", (ok[:3], twice[:4]), ("已答复", "没有答复"))
    check(tag + "答复：从停住的地方接着做完，期间补的话一起带到", (ended(sid), "主对话答复：用 CSV" in result(sid), "文件名用英文" in result(sid), "JSON" in result(sid)), ("done", True, True, False))
    check(tag + "答复：面板步骤里看得到一问一答", [s for s in labels(sid) if s.startswith(("向主对话提问", "主对话答复"))], ["向主对话提问：哪种格式", "主对话答复：用 CSV"])
    check(tag + "提问之后：结果卡和合成照旧各一次", bool(until(lambda: len(to_parent()) == woken + 2 and dispatch.WAKE_PREFIX in str(to_parent()[-1]))))
    idle()

    # ---- 不该问的、没人答的
    sid = spawn(P, "要问钱", "resume", batch="q2")
    check(tag + "花钱的事问不出去，告诉它走审批卡", (ended(sid), "只有用户能拍板" in result(sid), q("select count(*) from dispatch_mail where sub_id=%s", sid)), ("done", True, [(0,)]))
    until(lambda: q("select woke_at from subconversations where id=%s", sid)[0][0])
    idle()
    before = len(to_parent())
    sid = spawn(P, "要问的单向事", "none")
    check(tag + "单向派出的来问：系统叫它自己定，不打扰主对话", (ended(sid), "没有人在等着答复" in result(sid), len(to_parent())), ("done", True, before))
    sid = spawn(P, "要问三次", "poll")
    seen = []
    for i in range(3):
        until(lambda: q("select count(*) from dispatch_mail where sub_id=%s and kind='question'", sid)[0][0] == i + 1)
        if i == 0:
            time.sleep(0.3)
            check(tag + "poll 的提问：不唤醒主对话", len(to_parent()), before)
            server.request("POST", f"/threads/{P}/runs", {"input": {"messages": [{"role": "human", "content": "在吗"}]}})
            check(tag + "poll 的提问：主对话下次开口时看到", bool(until(lambda: dispatch.ASK_PREFIX in said_to()[-2] and "第 1 问" in said_to()[-2])))
        with Ctx(P):
            seen.append(raw(T.answer_subconversation)(sub_id=sid, answer=f"答{i}")[:3])
    check(tag + "问满次数后系统代答，不会没完没了", (seen, ended(sid), result(sid).count("主对话答复"), "已经问过 3 次" in result(sid)), (["已答复"] * 3, "done", 4, True))

    # ---- 同时有审批卡和提问：各走各的
    sid = spawn(P, "要问又要批", "none")
    card = until(lambda: (task_progress.task_progress(sid) or {}).get("approval"))
    check(tag + "同时要批又在问：面板上只有审批卡", (card or {}).get("value", {}).get("type"), "approval_request")
    until(lambda: q("select 1 from dispatch_mail where sub_id=%s and kind='answer' and read_at is not null", sid))
    time.sleep(0.4)
    ran.clear()
    code = until(lambda: tasks.decide_task(sid, card["interrupt_id"], "approve")[1] == 200)
    check(tag + "答复不会顶替批准；批了才执行", (code, ended(sid), ran), (True, "done", ["risky 两样"]))
    sid = spawn(P, "要问的事，问完就叫停", "poll")
    until(lambda: q("select 1 from dispatch_mail where sub_id=%s", sid))
    with Ctx(P):
        raw(T.stop_subconversation)(sub_id=sid)
        gone = raw(T.answer_subconversation)(sub_id=sid, answer="x")
    check(tag + "叫停了就不收答复", (ended(sid), gone[:4]), ("cancelled", "没有答复"))
    with Ctx(P, "q9"):
        raw(T.continue_subconversation)(sub_id=sid, task="直接用表格", title="直接做", reply="none")
    check(tag + "停在提问上被叫停的，也能接着派", ended(newest()), "done")

print("失败", BAD, flush=True)
os._exit(bool(BAD))
