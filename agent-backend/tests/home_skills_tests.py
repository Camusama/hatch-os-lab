#!/usr/bin/env python3
"""文件层技能清单的离线测试：假文件服务，不连 PG / 模型；VM 相关函数一被调用就算失败。
    cd agent-backend
    env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/home_skills_tests.py
"""
import json
import os
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BRIEF = "# 天气简报（指令型技能示例）\n\n被要求做天气简报时，严格按这个格式回答，不要调用任何工具取数；\n若没有真实数据，就用示例数据：\n\n- 第一行\n"
FILES = {"skills/weather-brief/SKILL.md": BRIEF,
         "skills/meta/SKILL.md": '---\nname: meta\ndescription: "写周报用"\n---\n# 别的标题\n正文\n',
         "skills/hello/current": "print(1)"}
MODE = {"list": "ok", "read": "ok"}


class FakeFS(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        b = body.encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        p = urllib.parse.parse_qs(u.query)["path"][0]
        if u.path == "/list":
            if MODE["list"] == "none":
                return self._send(404, '{"error": "not a directory"}')
            if MODE["list"] == "500":
                return self._send(500, '{"error": "boom"}')
            names = sorted({k.split("/")[1] + "/" for k in FILES})
            return self._send(200, json.dumps({"path": p, "entries": names + ["readme.txt"]}))
        if MODE["read"] == "503":
            return self._send(503, '{"error": "home volume is not mounted"}')
        if p in FILES:
            return self._send(200, FILES[p])
        self._send(404, '{"error": "not a file"}')


srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeFS)
threading.Thread(target=srv.serve_forever, daemon=True).start()
for k in ("DATABASE_URL", "LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL"):
    os.environ.pop(k, None)
os.environ["HOME_API_URL"] = f"http://127.0.0.1:{srv.server_port}"
os.environ["AGENT_LOOP_EVENTS_FILE"] = os.devnull   # 别把模拟动作写进真的事件日志
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))

from integrations.hatchos import edge_client
from agent.compute import cells
from agent.files import home_skills  # noqa: E402
from agent.tools import home as G, registry  # noqa: E402,F401

BAD = 0
vm = []
cells.ensure_awake = lambda *a, **k: vm.append(a) or "不许叫醒"
edge_client.request = lambda *a, **k: vm.append(a) or {"error": "不许碰"}


def check(name, ok, detail=""):
    global BAD
    BAD += not ok
    print(("PASS  " if ok else "FAIL  ") + name + (f"  —— {detail}" if detail and not ok else ""))


def ls():
    return G.list_home_skills.invoke({})


out = ls()
check("没有元数据：标题 + 第一句", "- weather-brief：天气简报（指令型技能示例）：被要求做天气简报时" in out, out)
check("有元数据：用 description", "- meta：写周报用" in out, out)
check("只有脚本、没有说明书的不列", "hello" not in out, out)
P = home_skills.purpose
check("多行 description", P("---\ndescription: >\n  第一行\n  第二行\nname: x\n---\n") == "第一行 第二行")
check("只有正文", P("就一句。还有一句。") == "就一句。")
check("空说明书", P("") == "（说明书没写用途）")
check("用途有长度上限", len(P("长" * 999)) == home_skills.PURPOSE_MAX)

out = G.load_skill.invoke({"name": "weather-brief"})
check("按准确名字读到原文", out == BRIEF, out)
out = G.load_skill.invoke({"name": "天气简报"})
check("名字不准：回执里带着清单", "- weather-brief：" in out, out)

FILES["skills/tricky/SKILL.md"] = "# 排错\n遇到 not a file 这种报错时，先看路径。\n"
out = G.load_skill.invoke({"name": "tricky"})
check("说明书开头碰巧有 not a file：照样给原文", out == FILES.pop("skills/tricky/SKILL.md"), out)

FILES["skills/new/SKILL.md"] = "# 新技能\n刚放进去。\n"
check("不缓存：新放的立刻看得到", "- new：新技能：刚放进去。" in ls())
del FILES["skills/new/SKILL.md"]
check("不缓存：删掉的立刻消失", "- new" not in ls())

MODE["list"] = "none"
check("没有 skills 文件夹 → 说没有", ls() == "家目录里还没有说明书型技能。", ls())
MODE["list"] = "500"
check("列目录出错 → 说没读到，不说没有", ls().startswith("技能清单没有读到"), ls())
MODE.update(list="ok", read="503")
check("读说明书出错 → 说没读到，不漏报", ls().startswith("技能清单没有读到"), ls())
check("全程没有碰 VM", not vm, str(vm))
sys.exit(1 if BAD else 0)
