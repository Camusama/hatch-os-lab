#!/usr/bin/env python3
"""等同界面里「立即运行定时任务」：把 daily-brief 设为立即到期并唤醒协调器。"""
import sys; sys.path.insert(0, 'src')
from dotenv import load_dotenv; load_dotenv('.env')
from agent import db, pace
with db.connect() as c:
    print(c.execute("update routines set next_due=now(), attempts=0 where name='daily-brief' returning name").fetchone())
pace._send_notify("run_routine_now:daily-brief")
