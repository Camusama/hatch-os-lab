"""任务卡步骤的后台原文（界面换词前）。只读。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/task-body-record.py 对话编号"""
import sys
from dotenv import load_dotenv
load_dotenv(".env"); sys.path.insert(0, "src")
from agent import db, hub
with db.connect() as c:
    rows = c.execute("select id, task from subconversations where parent_thread_id=%s", (sys.argv[1],)).fetchall()
for sid, task in rows:   # 先关连接再读步骤：task_progress 会检查表结构，连接开着会互相等
    print("【库里的派单正文】", task)
    print("【接口返回的步骤】")
    for s in hub.task_progress(sid)["steps"]: print("  ", s["label"])
