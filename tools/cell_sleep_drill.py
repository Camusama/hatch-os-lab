"""B11 快速版：不等 15 分钟，让主沙箱现在就按正式休眠流程睡下（用 agent-backend 的 venv 跑）。
直接调用编排层真正的 _cell_sleep_round()（刷新活动时间 → 判闲置 → 停容器 → 写 sleeping），
只在本进程里把闲置阈值换成几秒。不改线上配置，不重启集群。
没有覆盖：协调器自己等满 15 分钟到点触发；动过 pace.py 或休眠代码时才用完整版测它。
用法：cell_sleep_drill.py [阈值秒数，默认 10]。睡下后退出码 0；唤醒由界面上再发一条命令来测。"""
import os, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parents[1]
SECS = float(sys.argv[1]) if len(sys.argv) > 1 else 10.0
sys.path.insert(0, str(ROOT / "agent-backend/src")); os.chdir(ROOT / "agent-backend")
from dotenv import load_dotenv; load_dotenv(".env")
os.environ["CELL_IDLE_SLEEP_MINUTES"] = str(SECS / 60)
from agent import warden_lease
warden_lease.Lease.try_acquire = lambda self: False   # 本进程绝不当主，免得短阈值被拿去跑正式协调
from agent import graph as g

def q(sql):
    with g._sub_pg() as c: return c.execute(sql).fetchall()
def say(*a): print(time.strftime("%H:%M:%S"), *a, flush=True)
def done(code, *msg): say(*msg); os._exit(code)

try:
    others = [r[0] for r in q("select cell from cell_activity where state='running' and cell<>'sandbox'")]
    if others: done(2, "停手：还有别的 cell 醒着，会被一起停掉：", others)
    if q("select state from cell_activity where cell='sandbox'") != [("running",)]:
        done(2, "停手：主沙箱不是醒着的，先在界面上让它跑一条命令")
    t0 = time.time()
    while True:   # 等到真的空闲（pace 余温约 30 秒），不打断正在干活的对话
        tier = q("select tier from pace_state")[0][0]
        busy = q("select count(*) from subconversations where status='running'")[0][0]
        if tier == "idle" and not busy: break
        if time.time() - t0 > 90: done(2, f"停手：90 秒内没空闲下来（pace={tier}，运行中子对话 {busy}）")
        time.sleep(2)
    say(f"pace=idle，用时 {time.time()-t0:.0f}s；开始按 {SECS:g}s 阈值走正式休眠流程")
    for _ in range(6):
        g._cell_sleep_round()
        if q("select state from cell_activity where cell='sandbox'") == [("sleeping",)]: break
        time.sleep(5)
    state = q("select state from cell_activity where cell='sandbox'")[0][0]
    probe = g._cell_probe("sandbox")
    ok = state == "sleeping" and "error" in probe
    done(0 if ok else 1, "已睡下" if ok else "没睡下", f"state={state} 探活={'不通' if 'error' in probe else '仍通'} 共 {time.time()-t0:.0f}s")
except Exception as exc:
    done(1, "出错：", type(exc).__name__, exc)
