#!/usr/bin/env python3
"""失败上限演练：临时任务 drill-fail 的简报对话 id 是无效值，每次都真实失败，不调模型。
用法：fail_drill.py start | show | clean"""
import sys; sys.path.insert(0, 'src')
from dotenv import load_dotenv; load_dotenv('.env')
from agent import db, pace
N = 'drill-fail'
with db.connect() as c:
    if sys.argv[1] == 'start':
        c.execute("insert into routine_state (routine, check_name, cursor) select %s, check_name, case when check_name='subs' then '0' else cursor end from routine_state where routine='daily-brief'", (N,))
        c.execute("insert into routines (name, brief_thread_id, next_due) values (%s, 'not-a-thread', now())", (N,))
    elif sys.argv[1] == 'clean':
        print(c.execute("delete from routine_state where routine=%s", (N,)).rowcount, c.execute("delete from routines where name=%s", (N,)).rowcount)
    else:
        for r in c.execute("select to_char(ts at time zone 'America/Los_Angeles','HH24:MI:SS'), payload->>'attempt', payload->>'gave_up', left(payload->>'error',90) from loop_events where kind='routine' and payload->>'routine'=%s order by id", (N,)).fetchall(): print(r)
        print('表内：', c.execute("select attempts, to_char(next_due at time zone 'America/Los_Angeles','MM-DD HH24:MI:SS'), left(last_error,90) from routines where name=%s", (N,)).fetchone())
if sys.argv[1] == 'start': pace._send_notify('run_routine_now:' + N)
