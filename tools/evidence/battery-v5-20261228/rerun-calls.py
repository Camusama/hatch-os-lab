"""导出重跑对话的用户消息、工具调用、派单和最终回答。只读。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/rerun-calls.py 对话编号..."""
import json, sys
from dotenv import load_dotenv
load_dotenv(".env"); sys.path.insert(0, "src")
from agent import auth, db, hub
text = lambda m: m["content"] if isinstance(m["content"], str) else "".join(b.get("text", "") for b in m["content"] if isinstance(b, dict))
for tid in sys.argv[1:]:
    print("=" * 20, tid)
    for m in hub._http("GET", f"/threads/{tid}/state", None, timeout=15)["values"]["messages"]:
        for t in m.get("tool_calls") or []: print("【操作】", t["name"], json.dumps(t["args"], ensure_ascii=False))
        if m["type"] == "tool": print("【操作结果】", m.get("name"), text(m)[:300].replace("\n", " / "))
        elif text(m): print("【用户】" if m["type"] == "human" else "【回答】", text(m))
    with db.connect() as c:
        print("【派单】", c.execute("select count(*) from subconversations where parent_thread_id=%s", (tid,)).fetchone()[0], "个")
