"""B16 辅助检查：真实模型 + 真实系统提示词，文件服务和 VM 都是假的（独立进程，不连库、不碰线上）。
看两件事：大白话能不能对上说明书；VM 是不是只在说明书真要跑程序的那一步才被用到。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/b16-model-check.py [每句次数]
假文件服务里比线上多放一本要跑程序的说明书（loan-table），线上家目录没有它。"""
import json, os, sys, threading, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dotenv import load_dotenv
load_dotenv(".env")
FILES = {
 "skills/weather-brief/SKILL.md": "# 天气简报（指令型技能示例）\n\n被要求做天气简报时，严格按这个格式回答，不要调用任何工具取数；\n若没有真实数据，就用示例数据并明确标注「示例」：\n\n- 第一行必须以「天气简报：」开头\n- 第二行给出地点与体感温度\n- 最后一行固定为「洗车指数请结合降雨概率判断。」\n",
 "skills/loan-table/SKILL.md": "# 房贷还款表\n\n用户要还款表时用。\n\n1. 先读 memory/loan.md 拿到本金、年利率、年限。\n2. 用 python 跑一遍等额本息，算出月供和总利息，不许心算。\n3. 用两行回答：月供、总利息。\n",
 "memory/loan.md": "本金 450000，年利率 6.5%，30 年\n",
 "skills/hello/current": "print(1)"}
class FS(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = urllib.parse.parse_qs(u.query).get("path", [""])[0]
        if u.path == "/sandbox/skills": code, b = 200, json.dumps({"skills": [{"name": "weather.py", "bytes": 900}]})
        elif u.path == "/list": code, b = 200, json.dumps({"entries": sorted({k.split("/")[1] + "/" for k in FILES if k.startswith("skills/")})})
        elif p in FILES: code, b = 200, FILES[p]
        else: code, b = 404, '{"error": "not a file"}'
        b = b.encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", 0), FS); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["HOME_API_URL"] = os.environ["EDGE_URL"] = f"http://127.0.0.1:{srv.server_port}"
for k in ("DATABASE_URL", "MCP_CONFIG"): os.environ.pop(k, None)
sys.path.insert(0, "src")
from agent import warden_lease
warden_lease.Lease.try_acquire = lambda self: False
from agent import graph as G
G._exec_gate = lambda *a, **k: None
G._ensure_cell_awake = lambda *a, **k: None
G._touch_cell = lambda *a, **k: None
def edge(path, obj, **k):
    return {"output": "月供 2844.31\n总利息 573950.67", "exit": 0, "ms": 40} if "exec" in path else {"error": "技能库里没有这个技能"}
G._edge = edge
VM = {"sandbox_exec", "run_skill", "list_skills", "save_skill", "spawn_subconversation", "fork_sandbox"}
CASES = [("给我来一份天气简报", "weather-brief", False), ("用天气简报的格式写一份给我", "weather-brief", False),
         ("按老样子出个今天的天气播报，就那种固定格式的", "weather-brief", False),
         ("帮我出一份房贷还款表", "loan-table", True)]
def one(c):
    try:
        ms = G.graph.invoke({"messages": [("user", c[0])]}, {"recursion_limit": 30})["messages"]
    except Exception as e:
        return c, None, f"{type(e).__name__}: {e}"
    calls = [(t["name"], t["args"]) for m in ms for t in (getattr(m, "tool_calls", None) or [])]
    return c, calls, ms[-1].content
bad = 0
with ThreadPoolExecutor(4) as ex:
    for (q, skill, needs), calls, ans in ex.map(one, CASES * int((sys.argv[1:] or ["3"])[0])):
        names = [n for n, _ in calls or []]; vm = [i for i, n in enumerate(names) if n in VM]
        read = next((i for i, (n, a) in enumerate(calls or []) if n == "load_skill" and a.get("name") == skill), None)
        ok = calls is not None and read is not None and "找不到" not in str(ans) and (bool(vm) and min(vm) > read if needs else not vm)
        bad += not ok
        print(("过  " if ok else "不过"), q, "|", " → ".join(names), "|", str(ans).replace("\n", " / ")[:260], flush=True)
print("不过的次数：", bad); os._exit(bool(bad))
