#!/usr/bin/env python3
"""只读观察例行简报：每 N 秒取样，状态有变化或每 60 秒打印一行。
    cd agent-backend && .venv/bin/python ../tools/evidence/inbox-routine-20261228/watch.py 总秒数 间隔秒数"""
import sys, time
sys.path.insert(0, 'src')
from dotenv import load_dotenv; load_dotenv('.env')
from agent import db
total, step = int(sys.argv[1]), int(sys.argv[2])
end, last, shown = time.time() + total, None, 0
while time.time() < end:
    try:
        with db.connect() as c:
            c.execute("set transaction read only")
            r = c.execute("select attempts, claimed_until is not null, to_char(next_due at time zone 'America/Los_Angeles','MM-DD HH24:MI:SS'), last_error, to_char(last_ok_at at time zone 'America/Los_Angeles','HH24:MI:SS') from routines where name='daily-brief'").fetchone()
            st = dict(c.execute("select check_name, cursor from routine_state where routine='daily-brief'").fetchall())
            n = c.execute("select count(*), max(id) from loop_events where kind='touched' and payload->>'detail'='inbox.log'").fetchone()
            ev = c.execute("select count(*) filter (where payload->>'outcome'='succeeded'), count(*) filter (where payload->>'outcome'='failed') from loop_events where kind='routine'").fetchone()
        cur = (r, st, n, ev)
    except Exception as e:
        cur = f"取样失败 {type(e).__name__}"
    if cur != last or time.time() - shown >= 60:
        if isinstance(cur, str): print(time.strftime('%H:%M:%S'), cur, flush=True)
        else: print(time.strftime('%H:%M:%S'), f"已试={r[0]} 占用={r[1]} 下次={r[2]} 上次成功={r[4]} 上次错误={r[3]} 游标={st} 动态里inbox.log条数={n[0]}(最大id {n[1]}) 简报事件 成功={ev[0]} 失败={ev[1]}", flush=True)
        last, shown = cur, time.time()
    time.sleep(step)
