#!/usr/bin/env python3
"""例行简报的离线测试：假数据库、假文件服务、假编排服务，不连 PG / 模型。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/routine_tests.py
"""
import pathlib
import sys
import urllib.error

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from agent.background import routines as g
from integrations import lg_client
from agent.common import db, runctx
from integrations.r2 import home_client  # noqa: E402

BAD = 0


def check(name, got, want):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name)


R, STATE, TOUCHED, EVENTS, CALLS = {}, {}, [], [], []
NOW = [0]          # 分钟
LINE = '{"ts": 1.0, "payload": "周报\u2028已完成", "from": "bob"}\n'
HOME = {"raw": LINE}
RUN = {"out": {"messages": [{"type": "ai", "content": "简报"}]}}


class Rows(list):
    fetchall = lambda self: self
    fetchone = lambda self: self[0] if self else None


class PG:
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def execute(self, q, a=()):
        if q.startswith("select check_name"):
            return Rows(STATE.items())
        if q.startswith("select id, agent_name"):
            return Rows()
        if q.startswith("insert into routine_state"):
            STATE["inbox_noted"] = a[1]
        elif q.startswith("update routine_state"):
            STATE[a[2]] = a[0]
        elif "attempts=attempts+1" in q:
            if R["due"] > NOW[0] or (R["claimed"] or -1) >= NOW[0]:
                return Rows()
            R.update(attempts=R["attempts"] + 1, claimed=NOW[0] + a[0], due=NOW[0] + a[1])
            return Rows([(R["tid"], 24, R["attempts"], R["trigger"])])
        elif "last_ok_at" in q:
            R.update(attempts=0, claimed=None, due=NOW[0] + a[0] * 60, trigger="schedule")
        elif "last_error" in q:
            R.update(attempts=a[0], claimed=None, err=a[1], due=NOW[0] + a[2], trigger=a[3])
        elif "brief_thread_id=%s" in q:
            R["tid"] = a[0]
        else:
            raise AssertionError(q)
        return Rows()


def http(path, obj):
    CALLS.append((path, obj))
    if path == "/threads":
        return {"thread_id": obj.get("thread_id") or "new"}
    if isinstance(RUN["out"], Exception):
        raise RUN["out"]
    return RUN["out"]


db.connect, lg_client.post = lambda *a, **k: PG(), http
lg_client.ensure_thread = lambda tid, meta: http("/threads", {"thread_id": tid, "if_exists": "do_nothing"})
home_client.fetch = lambda op, path="": HOME["raw"]
runctx.record_touch = lambda *a: TOUCHED.append(a)
runctx.record_event_to = lambda tid, kind, **p: EVENTS.append((tid, kind, p))


def reset(**kw):
    R.clear(), STATE.clear(), TOUCHED.clear(), EVENTS.clear(), CALLS.clear()
    R.update(tid="old", attempts=0, claimed=None, due=0, err=None, trigger="schedule", **kw)
    STATE.update(inbox="0", subs="0")
    NOW[0] = 0
    HOME["raw"], RUN["out"] = LINE, {"messages": [{"type": "ai", "content": "简报"}]}


reset()
g.run("daily-brief")
check("JSON 行进了简报材料", "周报" in CALLS[-1][1]["input"]["messages"][0]["content"], True)
check("用原 id 补登记", (CALLS[0][1]["thread_id"], CALLS[0][1]["if_exists"]), ("old", "do_nothing"))
check("写进原对话", CALLS[1][0], "/threads/old/runs/wait")
check("行内特殊换行符不拆行，游标到 1", STATE["inbox"], "1")
check("文件层记一笔", len(TOUCHED), 1)
check("运行记录带结果摘要", (EVENTS[-1][2]["summary"], EVENTS[-1][2]["wrote"]), ("简报", True))
check("成功后排到 24 小时后", (R["due"], R["attempts"]), (1440, 0))
NOW[0] = 1440
g.run("daily-brief")
check("没有新内容：不记、不发", (len(TOUCHED), len(CALLS)), (1, 2))

reset()
RUN["out"] = urllib.error.HTTPError("u", 404, "Not Found", {}, None)
for t in range(0, 1440):
    NOW[0] = t
    g.run("daily-brief")
check("24 小时内一直失败：只试 3 次", len(EVENTS), 3)
check("第 3 次标明放弃", [e[2]["gave_up"] for e in EVENTS], [False, False, True])
check("运行记录写明为什么跑：到点、之后是重试，放弃后又从到点算起", ([e[2]["trigger"] for e in EVENTS], R["trigger"]), (["schedule", "retry", "retry"], "schedule"))
check("失败原因留在表里", "404" in R["err"], True)
check("同一批内容重试只记一笔", len(TOUCHED), 1)
check("失败不推进游标", STATE["inbox"], "0")
NOW[0], RUN["out"] = 1500, {"messages": [{"type": "ai", "content": "简报"}]}
g.run("daily-brief")
check("下个周期恢复后同一批补上", (STATE["inbox"], EVENTS[-1][2]["outcome"]), ("1", "succeeded"))

for name, out in (("run 出错但回 200", {"__error__": {"error": "X"}}),
                  ("停在审批卡", {"__interrupt__": [1], "messages": []}),
                  ("没写出简报", {"messages": [{"type": "human", "content": "x"}]})):
    reset()
    RUN["out"] = out
    g.run("daily-brief")
    check(name + "：算失败", (EVENTS[-1][2]["outcome"], STATE["inbox"]), ("failed", "0"))

reset()
HOME["raw"] = '{"error": "not a file"}'
g.run("daily-brief")
check("文件还没有：不是失败，记一笔「没有新内容」", ([(e[2]["outcome"], e[2]["wrote"]) for e in EVENTS], R["due"]), ([("succeeded", False)], 1440))
reset()
HOME["raw"] = "家目录 API 出错：timed out"
g.run("daily-brief")
check("文件服务连不上：算失败，不当成没有新内容", EVENTS[-1][2]["outcome"], "failed")

reset(claimed_note=None)
R["claimed"] = 10
g.run("daily-brief")
check("已有一次在跑：不重复启动", CALLS, [])
reset()
STATE["inbox"] = "9"
g.run("daily-brief")
check("家目录重置过：从头读", STATE["inbox"], "1")

print("失败", BAD)
sys.exit(bool(BAD))
