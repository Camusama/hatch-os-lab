import sys,time,runpy; sys.path.insert(0,'src')
from dotenv import load_dotenv; load_dotenv('.env')
from agent import graph as g, db
T='01a2b114-a34c-765f-99be-d9355f501bc2'
def snap():
    with db.connect() as c:
        c.execute("set transaction read only")
        r=c.execute("select brief_thread_id,attempts,claimed_until is not null,last_error,to_char(last_ok_at at time zone 'America/Los_Angeles','HH24:MI:SS') from routines where name='daily-brief'").fetchone()
        return (*r,c.execute("select count(*) from checkpoints where thread_id=%s",(T,)).fetchone()[0])
t=lambda:time.strftime('%H:%M:%S')
print(t(),'跑之前',snap(),flush=True)
print(t(),'唤醒 peer-bob:',g._ensure_cell_awake('peer-bob') or '醒着',flush=True)
txt='这是一条验收测试消息：确认每日简报能在左栏看到，可以忽略。'
p=g._edge('/propose-bob',{'payload':txt,'to':'user'})
print(t(),'提议',p.get('decision'),p.get('error'),flush=True)
if p.get('decision')!='approved': sys.exit(1)
s=g._edge('/send-bob',{'payload':txt,'approval_hash':p['hash'],'to':'user'})
print(t(),'发送','error' in s and s or 'ok',flush=True)
if 'error' in s: sys.exit(1)
old=snap()[4]
sys.argv=['trigger']; runpy.run_path('../tools/evidence/inbox-routine-20261228/trigger.py')
print(t(),'已触发',flush=True)
last=None
for _ in range(80):
    x=snap()
    if x!=last: print(t(),'对话/已试/占用/上次错误/上次成功/检查点数',x,flush=True); last=x
    if x[4]!=old and not x[2]: break
    time.sleep(1)
