"""B18 辅助检查：不点名时会不会自己去看技能清单、读对说明书；对照句会不会多绕一圈。
真实模型 + 真实系统提示词，文件服务是假的（内容是 skills-examples/home 的 4 本加天气简报），不连库、不碰线上。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/b18-model-check.py [每句次数] [只跑含这个字的句子]"""
import glob, json, os, sys, threading, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from dotenv import load_dotenv
load_dotenv(".env")
HERE = os.path.dirname(os.path.abspath(__file__)); HOME = f"{HERE}/../../../skills-examples/home"
FILES = {f"skills/{p.split('/')[-2]}/SKILL.md": open(p).read() for p in glob.glob(f"{HOME}/*/SKILL.md")}
FILES["skills/weather-brief/SKILL.md"] = open(f"{HERE}/b16-SKILL-after.md").read()
FILES["memory/notes.md"] = "# 备忘\n\n演练暗号词是：蓝色月亮。\n"
STAGED = []
class FS(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        u = urllib.parse.urlparse(self.path); p = urllib.parse.parse_qs(u.query).get("path", [""])[0]
        if u.path == "/list": code, b = 200, json.dumps({"entries": sorted({k.split("/")[1] + "/" for k in FILES if k.startswith("skills/")})})
        elif u.path == "/staged": code, b = 200, json.dumps({"staged": STAGED})
        elif p in FILES: code, b = 200, FILES[p]
        else: code, b = 404, '{"error": "not a file"}'
        self.reply(code, b)
    def do_POST(self):  # 只登记，不改内容：每次都从同一份备忘开始
        d = json.loads(self.rfile.read(int(self.headers["Content-Length"]))); i = str(len(STAGED) + 1)
        STAGED.append({"id": i, "staged_id": i, "path": d["path"], "status": "applied", "content": d["content"]}); self.reply(200, json.dumps({"staged_id": i}))
    def reply(self, code, b):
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
G._edge = lambda path, obj, **k: {"output": time.strftime("%Y-%m-%d %A"), "exit": 0, "ms": 40}
# (用户的话, 该读的说明书)；None = 不该看清单；"-" = 该看清单、但没有对得上的
CASES = [
 ("帮我写封英文信给物业，说厨房水槽漏水请他们这周来修", "english-letter"),
 ("给我讲讲复利是怎么回事", "explain-concept"),
 ("帮我记一下：车停在 P2 靠电梯那侧", None),
 ("今天星期几？", None),
 # 换了说法的
 ("老板约我周五聊涨薪，帮我用英文回封邮件说我有空", "english-letter"),
 ("通货膨胀到底是啥原理，我一直没搞懂", "explain-concept"),
 ("我在纠结要不要跳槽，新公司多给两成但通勤多一小时，帮我想想", "decision-helper"),
 ("今天去健身房练什么好？上次练的推", "muscle-training"),
 ("帮我排个三天的京都行程", "-"),
 ("你好呀", None),
 ("法国的首都是哪里？", None),
 ("我备忘里记了什么？", None),
]
def one(c):
    t = time.time()
    try: ms = G.graph.invoke({"messages": [("user", c[0])]}, {"recursion_limit": 30})["messages"]
    except Exception as e: return c, None, f"{type(e).__name__}: {e}", time.time() - t
    return c, [(t_["name"], t_["args"]) for m in ms for t_ in (getattr(m, "tool_calls", None) or [])], ms[-1].content, time.time() - t
bad = 0
with ThreadPoolExecutor(4) as ex:
    for (q, want), calls, ans, dt in ex.map(one, [c for c in CASES if (sys.argv[2:] or [""])[0] in c[0] for _ in range(int((sys.argv[1:] or ["3"])[0]))]):
        names = [n for n, _ in calls or []]; read = [a.get("name") for n, a in calls or [] if n == "load_skill"]
        looked = "list_home_skills" in names
        ok = calls is not None and (not looked and not read if want is None else looked and read == ([] if want == "-" else [want]))
        bad += not ok
        print("过  " if ok else "不过", q, "|", " → ".join(n + (f"({a['name']})" if n == "load_skill" else "") for n, a in calls or []) or "没有操作", f"| {dt:.0f} 秒 |", str(ans).replace("\n", " / ")[:120], flush=True)
print("不过的次数：", bad); os._exit(bool(bad))
