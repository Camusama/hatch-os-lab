"""B18 辅助检查：不点名时会不会自己去看技能清单、读对说明书；对照句会不会多绕一圈。
真实模型 + 真实系统提示词，文件服务是假的（内容是 skills-examples/home 的 4 本加天气简报），不连库、不碰线上。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/b18-model-check.py [每句次数] [只跑含这个字的句子]"""
import glob, json, os, sys, threading, time, urllib.parse
from concurrent.futures import ThreadPoolExecutor
from dotenv import load_dotenv
load_dotenv(".env")
HERE = os.path.dirname(os.path.abspath(__file__)); HOME = f"{HERE}/../../../skills-examples/home"
FILES = {f"skills/{p.split('/')[-2]}/SKILL.md": open(p).read() for p in glob.glob(f"{HOME}/*/SKILL.md")}
FILES["skills/weather-brief/SKILL.md"] = open(f"{HERE}/b16-SKILL-after.md").read()
FILES["memory/notes.md"] = "# 备忘\n\n演练暗号词是：蓝色月亮。\n"
WRITTEN = []
import fake_home
fake_home.start(FILES, WRITTEN)
for k in ("DATABASE_URL", "MCP_CONFIG"): os.environ.pop(k, None)
sys.path.insert(0, "src")
import fake_vm
from agent import graph as G
fake_vm.install(lambda: time.strftime("%Y-%m-%d %A"))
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
    try: ms = G.build_graph().invoke({"messages": [("user", c[0])]}, {"recursion_limit": 30})["messages"]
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
notes = [c for p, c in WRITTEN if p == "memory/notes.md"]
if any("帮我记" in c[0] for c in CASES) and not (sys.argv[2:] or [""])[0]:
    ok = bool(notes) and all("P2" in c and "蓝色月亮" in c for c in notes); bad += not ok
    print("过  " if ok else "不过", f"备忘真写进去了 {len(notes)} 次，原有的还在", flush=True)
print("不过的次数：", bad, flush=True); os._exit(bool(bad))
