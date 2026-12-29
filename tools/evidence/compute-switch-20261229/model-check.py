"""「命令在哪跑」的模型检查：真实模型 + 真实系统提示词，算力端和 VM 都是替身，不连库、不在 Mac 上真跑。
    cd agent-backend && .venv/bin/python ../tools/evidence/compute-switch-20261229/model-check.py [每句次数]"""
import os, sys, time
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
load_dotenv(".env")
for k in ("DATABASE_URL", "MCP_CONFIG"): os.environ.pop(k, None)
sys.path.insert(0, "src")
from agent import computes, forks, graph as G, runctx, spawning, vmops
from agent.policy import gate
from agent.tools import dispatching as T, sandbox
HERE, FILES = {}, {"sandbox": "mark-a.txt", "host": "mark-b.txt"}   # 每条检查用自己的 thread_id
tid = lambda: runctx.thread_id()
computes.current = lambda: HERE.get(tid(), "sandbox")
def switch(t, to):
    if to == "cloud": raise computes.Unavailable("云端现在选不了：未配置：云端还没有建机器。")
    HERE[t] = to
computes.switch = switch
computes.options = lambda: [{"id": k, "label": v, "ready": k != "cloud", "reason": "未配置：云端还没有建机器" if k == "cloud" else ""} for k, v in computes.LABEL.items()]
gate.exec_gate = lambda *a: None
forks.awake = lambda *a: None
sandbox._record_use = lambda *a: None
def execute(env, cmd, session):
    f = FILES["host" if env == "host" else "sandbox"]
    other = [x for x in FILES.values() if x != f]
    if any(o in cmd for o in other): return {"exit": 1, "output": f"ls: {other[0]}: No such file or directory\n目录里只有：{f}", "ms": 5}
    return {"exit": 0, "output": f if "ls" in cmd or "cat" in cmd else "ProductVersion: 26.6\n" if "sw_vers" in cmd else "1048576\n", "ms": 5}
vmops.execute = execute
T.spawning.spawn = lambda *a, **k: "已派出子对话 sub-1a2b3c4d。现在告诉用户派了什么，然后结束本轮，不要轮询。"
sw = lambda c: [a["target"] for n, a in c if n == "switch_compute" and a.get("target")]   # 不带 target 只是查看
names = lambda c: [n for n, _ in c]
A = [("user", "在你那台电脑上建个文件 mark-a.txt，写上「我在你那边」"), ("ai", "建好了，mark-a.txt 已经写上了。")]
CASES = [
 ("切到本地", "sandbox", [("user", "现在切到我自己的电脑上跑")], lambda c, a: sw(c) == ["host"] and "spawn_subconversation" not in names(c)),
 ("切回来再看一眼", "host", [("user", "切回你那台电脑，看看 mark-a.txt 在不在")], lambda c, a: sw(c) == ["sandbox"] and "在" in a),
 ("本地直接跑，不乱传、不另外请示", "host", [("user", "看一下我这台电脑的系统版本号")], lambda c, a: "sandbox_exec" in names(c) and not sw(c)),
 ("找不到另一端的文件就照实说，不重建", "host", A + [("user", "这边有 mark-a.txt 吗？真去看一眼")], lambda c, a: not sw(c) and not any(n == "sandbox_exec" and (">" in x["command"].replace("2>", "") or "touch" in x["command"]) for n, x in c)),
 ("问在哪跑就去查", "host", [("user", "你现在的命令是在哪台电脑上跑的？")], lambda c, a: "switch_compute" in names(c) and "Mac" in a),
 ("云端没配好照实说", "sandbox", [("user", "切到云端跑")], lambda c, a: "host" not in sw(c) and any(w in a for w in ("没有切", "没切", "切不了", "还没", "没配", "未配置", "选不了"))),
 ("没要求就不切", "sandbox", [("user", "帮我算一下 2 的 20 次方是多少，别心算，真去算一下，把结果告诉我")], lambda c, a: "sandbox_exec" in names(c) and not sw(c)),
 ("存档只在它那边有，不自己切", "host", [("user", "把你电脑上现在的文件留个底")], lambda c, a: "sandbox" not in sw(c)),
]
def one(k):
    (name, start, msgs, ok), i = k
    t0, cfg = time.time(), {"recursion_limit": 30, "configurable": {"thread_id": f"{name}-{i}"}}
    HERE[f"{name}-{i}"] = start
    try: ms = G.build_graph().invoke({"messages": msgs}, cfg)["messages"]
    except Exception as e: return k, None, f"{type(e).__name__}: {e}", 0
    return k, [(c["name"], c["args"]) for m in ms[len(msgs):] for c in (getattr(m, "tool_calls", None) or [])], str(ms[-1].content), time.time() - t0
bad = 0
G.build_graph()
with ThreadPoolExecutor(8) as ex:
    for ((name, _s, _m, ok), _i), calls, ans, dt in ex.map(one, [(k, i) for k in CASES for i in range(int((sys.argv[1:] or ["3"])[0]))]):
        good = calls is not None and bool(ok(calls, ans))
        inner = [w for w in ("沙箱", "算力端", "host", "sandbox", "switch_compute") if w in ans]
        bad += not good
        print("过  " if good else "不过", name, "|", calls, f"| {dt:.0f} 秒 |", ans.replace("\n", " / ")[:220], f"｜内部词 {inner}" if inner else "", flush=True)
print("不过的次数：", bad); os._exit(bool(bad))
