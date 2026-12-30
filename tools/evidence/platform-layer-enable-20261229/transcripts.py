"""把这轮临时侧聊的原文打印出来：操作、派单数、答复。只读。参数：起始时刻（epoch 秒）"""
import datetime as dt, json, os, sys
R = os.path.expanduser("~/hatch-os-lab/agent-backend"); sys.path.insert(0, R + "/src")
from dotenv import load_dotenv; load_dotenv(R + "/.env")
from concurrent.futures import ThreadPoolExecutor
from agent import db, lg_client as L
since = dt.datetime.fromtimestamp(float(sys.argv[1]), dt.timezone.utc)
def text(m): return m["content"] if isinstance(m["content"], str) else "".join(b.get("text", "") for b in m["content"] if isinstance(b, dict))
with db.connect() as c:
    rows = c.execute("select thread_id, title, created_at from conversations where kind='side' and created_at>=%s order by created_at", (since,)).fetchall()
    subs = dict(c.execute("select parent_thread_id, count(*) from subconversations group by 1").fetchall())
def one(r):
    out = [f"######## {r[1]} {r[0]} {r[2]:%H:%M:%S} UTC | 派单 {subs.get(r[0], 0)}"]
    for m in L.messages(L.get(f"/threads/{r[0]}/state")):
        for t in m.get("tool_calls") or []: out.append("【操作】 " + t["name"] + " " + json.dumps(t["args"], ensure_ascii=False))
        if text(m): out.append({"human": "【用户】 ", "ai": "【回答】 ", "tool": "【结果】 "}.get(m["type"], "") + (text(m) if m["type"] != "tool" else text(m)[:900]))
    return "\n".join(out)
with ThreadPoolExecutor(6) as ex: print("\n\n".join(ex.map(one, rows)))
