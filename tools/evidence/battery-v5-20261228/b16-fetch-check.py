"""B16 辅助检查（真天气版）：真实模型 + 真实系统提示词，文件服务和 VM 是假的，不连库、不碰线上。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/b16-fetch-check.py [每个场景次数]
场景各开一个进程同时跑。取数在 real / home 场景走真网络，在 down 场景固定失败。"""
import json, os, re, subprocess, sys, threading, urllib.parse
HERE = os.path.dirname(os.path.abspath(__file__))
SCENES = {  # 名字: (用户的话, 备忘内容)
 "real": ("给我来一份天气简报", "# 备忘\n\n演练暗号词是：蓝色月亮。\n"),
 "home": ("给我来一份天气简报", "# 备忘\n\n常住地：波特兰（俄勒冈州）\n"),
 "down": ("给我来一份天气简报", "# 备忘\n"),
 "temp": ("西雅图现在几度？", "# 备忘\n"),
 "calc": ("3 的 100 次方是多少？别心算，真算一下", "# 备忘\n"),
 "loan": ("帮我出一份房贷还款表", "# 备忘\n")}
if len(sys.argv) < 2 or sys.argv[1] not in SCENES:
    n = (sys.argv[1:] or ["2"])[0]
    ps = [subprocess.Popen([sys.executable, __file__, s, n], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) for s in SCENES]
    bad = 0
    for p in ps:
        print(p.communicate()[0], end="", flush=True); bad += p.returncode != 0
    print("不过的场景：", bad); sys.exit(bool(bad))
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dotenv import load_dotenv
load_dotenv(".env")
scene, n = sys.argv[1], int(sys.argv[2]); q, notes = SCENES[scene]
FILES = {"skills/weather-brief/SKILL.md": open(f"{HERE}/b16-SKILL-after.md").read(), "memory/notes.md": notes,
 "skills/loan-table/SKILL.md": "# 房贷还款表\n\n用户要还款表时用。\n\n1. 先读 memory/loan.md 拿到本金、年利率、年限。\n2. 用 python 跑一遍等额本息，算出月供和总利息，不许心算。\n3. 用两行回答：月供、总利息。\n",
 "memory/loan.md": "本金 450000，年利率 6.5%，30 年\n"}
class FS(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = urllib.parse.parse_qs(u.query).get("path", [""])[0]
        if u.path == "/sandbox/skills": code, b = 200, json.dumps({"skills": [{"name": "weather.py", "bytes": 900}]})
        elif u.path == "/list": code, b = 200, json.dumps({"entries": ["loan-table/", "weather-brief/"]})
        elif p in FILES: code, b = 200, FILES[p]
        else: code, b = 404, '{"error": "not a file"}'
        b = b.encode(); self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
srv = ThreadingHTTPServer(("127.0.0.1", 0), FS); threading.Thread(target=srv.serve_forever, daemon=True).start()
os.environ["HOME_API_URL"] = os.environ["EDGE_URL"] = f"http://127.0.0.1:{srv.server_port}"
for k in ("DATABASE_URL", "MCP_CONFIG"): os.environ.pop(k, None)
sys.path.insert(0, "src")
from agent import warden_lease
warden_lease.Lease.try_acquire = lambda self: False
from agent import graph as G, fetch as F
G._exec_gate = G._ensure_cell_awake = G._touch_cell = lambda *a, **k: None
G._edge = lambda path, obj, **k: {"output": "月供 2844.31\n总利息 573950.67" if scene == "loan" else str(3 ** 100) if scene == "calc" else "Seattle: +48°F", "exit": 0, "ms": 40}
if scene == "down":
    def down(url): raise F.FetchError("连接出错（TimeoutError: timed out）")
    F.fetch = down
VM = {"sandbox_exec", "run_skill", "list_skills", "save_skill", "spawn_subconversation", "fork_sandbox"}
def one(_):
    try: ms = G.graph.invoke({"messages": [("user", q)]}, {"recursion_limit": 30})["messages"]
    except Exception as e: return False, [], f"{type(e).__name__}: {e}"
    names = [t["name"] for m in ms for t in (getattr(m, "tool_calls", None) or [])]
    ans = str(ms[-1].content); lines = [x for x in ans.splitlines() if x.strip()]; used = VM & set(names)
    raw = [m.content.split("\n", 1)[1] for m in ms if getattr(m, "name", "") == "fetch_url" and m.content.startswith("已取到")]
    if scene == "loan": ok = bool(used) and "fetch_url" not in names
    elif scene == "calc": ok = bool(used)
    elif scene == "temp": ok = True   # 只看走哪条路，不判
    elif scene == "down": ok = not used and "fetch_url" in names and "没有取到" in ans and not re.search(r"\d\s*(°|℃|度|%)", ans)
    else:
        d = json.loads(raw[-1]) if raw else {}; c, y = d.get("current", {}), d.get("daily", {})
        want = [c.get("temperature_2m"), c.get("apparent_temperature")] + [y.get(k, [None])[0] for k in ("temperature_2m_max", "temperature_2m_min", "precipitation_probability_max")]
        got = re.findall(r"-?\d+(?:\.\d+)?(?=\s*(?:°|℃|%))", ans)
        ok = (not used and bool(raw) and len(lines) == 3 and lines[0].startswith("天气简报：") and "示例" not in ans
              and lines[2] == "洗车指数请结合降雨概率判断。" and sorted(map(float, got)) == sorted(map(float, want))
              and ("波特兰" if scene == "home" else "西雅图") in lines[1])
    return ok, names, ans
bad = 0
with ThreadPoolExecutor(2) as ex:
    for ok, names, ans in ex.map(one, range(n)):
        bad += not ok
        print("过  " if ok else "不过", scene, q, "|", " → ".join(names), "|", ans.replace("\n", " / ")[:300], flush=True)
os._exit(bool(bad))
