#!/usr/bin/env python3
"""整套 HatchOS 装在 Sprites 里那一端的离线测试。平台接口换成假的，送信的小程序真跑，入口 edge 是一个假服务。
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/hatch_cloud_tests.py
测不到的：真机器的睡醒、里面各间真的隔离。那些用 tools/machine_check.py hatch_cloud 和 deploy/sprites/check.sh 验。"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "agent-backend/src"))
os.environ.update(AGENT_LOOP_EVENTS_FILE=os.devnull, DATABASE_URL="postgresql://secret@127.0.0.1:9/x", SPRITES_TOKEN="good")
from agent.compute import computes, hatch, providers, vmops  # noqa: E402
from agent.files import areas  # noqa: E402
from agent.policy import card_rules  # noqa: E402
from integrations.hatchos import listening, rules  # noqa: E402
from integrations.hatchos.memory_client import Unavailable  # noqa: E402
from integrations.heard import Cut  # noqa: E402
from integrations.rented import FILES_TOOL  # noqa: E402
from integrations.sprites import hatchos  # noqa: E402

BAD = 0
TMP = pathlib.Path(tempfile.mkdtemp())


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


# ---- 假入口：记下来了什么，按顺序回
letters, answers, approvals, believed = [], [], [], [{}]


class Edge(BaseHTTPRequestHandler):
    def log_message(self, *_a):
        pass

    def reply(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/policy":   # 审批那一关现在认的等级
            self.send_response(200)
            self.end_headers()
            return self.wfile.write(json.dumps({"levels": believed.pop(0) if len(believed) > 1 else believed[0]}).encode())
        approvals.append(self.headers["X-Approval-Id"])
        letters.append((self.path, self.headers["X-Main-Agent-Token"], json.loads(raw or b"null")))
        code, said = answers.pop(0)
        self.send_response(code)
        self.end_headers()
        self.wfile.write(json.dumps(said).encode())
    do_GET = do_POST = reply


edge = ThreadingHTTPServer(("127.0.0.1", 0), Edge)
threading.Thread(target=edge.serve_forever, daemon=True).start()
(TMP / "env").write_text("OTHER=1\nMAIN_AGENT_TOKEN=inside-only\n")
# 假 docker：里面那个库。收到的规矩记下来，回一个批准编号；有 broken 这个文件就是库坏了
(TMP / "docker").write_text(f"""#!/bin/sh
[ -e {TMP}/broken ] && {{ echo 库坏了 >&2; exit 1; }}
for a; do case $a in rules=*) echo "${{a#rules=}}" >> {TMP}/rules;; esac; done
cat > {TMP}/sql; echo 41
""")
(TMP / "docker").chmod(0o755)

# ---- 假机器：送信真跑；进沙箱的只记下来
ran, put, cuts = [], {}, []


def talk(name, argv, timeout, hear, user=""):
    ran.append((name, argv, user))
    if cuts:
        raise cuts.pop(0)
    if argv[0] == "python3":
        argv = [sys.executable, *(a.replace("@/tmp/", f"@{TMP}/") for a in argv[1:])]
        p = subprocess.run(argv, capture_output=True, text=True, env={"PATH": f"{TMP}:/usr/bin:/bin", "HATCH_EDGE": f"http://127.0.0.1:{edge.server_port}", "HATCH_SETTINGS": str(TMP / "env")})
        hear(p.stdout)
        return p.returncode, p.stderr
    if argv[-2:] == ["sh", "-c"] or FILES_TOOL[0] in argv:
        hear(json.dumps({"code": 200, "path": "workspace", "items": [], "entries": []}) + "\n")
    return 0, ""


hatchos.shell.talk = talk
hatchos.shell.put = lambda name, path, data: put.update({path: data}) or (TMP / pathlib.Path(path).name).write_bytes(data)
M = hatchos.HatchOSInSprites()
M.is_up = lambda cell: True

# ---- 命令：走里面的入口，口令不出机器
answers[:] = [(200, {"running": True, "more": "一", "at": 3}), (200, {"running": False, "more": "二", "at": 6, "exit": 0, "output": "一二", "stdout": "一二", "stderr": ""})]
heard = []
r = M.exec("sandbox", "echo 一; echo 二", session="main@t", timeout=20, run_id="r1", tell=heard.append)
check("结果原样带回，边跑边听得到", (r, heard), ({"exit": 0, "output": "一二", "stdout": "一二", "stderr": ""}, ["一", "二"]))
check("先送命令，再拿同一个编号接着听", [(p, b["run_id"], b.get("cmd"), b.get("at")) for p, _, b in letters],
      [("/sandbox/exec", "r1", "echo 一; echo 二", None), ("/sandbox/output", "r1", None, 3)])
check("口令是在机器里现读的，后台没经手", ({t for _, t, _ in letters}, "inside-only" in json.dumps(ran, ensure_ascii=False)), ({"inside-only"}, False))
letters.clear()
answers[:] = [(200, {"running": False, "exit": 0, "output": ""})]
M.exec("sandbox", "echo " + "长" * 4000)
check("太长的先放成文件再送，内容一字不少", (letters[0][2]["cmd"], [a for a in ran[-1][1] if a.startswith("@")] != []), ("echo " + "长" * 4000, True))
answers[:] = [(403, {"error": "denied by sentinel"})]
check("里面那一关说不行，就是不行，不重试", (M.exec("sandbox", "x")["error"], answers), ("denied by sentinel", []))
cuts[:] = [Cut("断了")]
answers[:] = [(200, {"running": False, "exit": 7, "output": "跑完了"})]
check("送出去就断了，说不准跑没跑：只接着听，不重跑", (M.exec("sandbox", "x", run_id="r2")["exit"], letters[-1][0], letters[-1][2]["run_id"]), (7, "/sandbox/output", "r2"))
answers[:] = [(502, {"error": "approval levels unavailable, refusing (fail-closed)"}), (200, {"running": True, "at": 0}), (502, {"error": "断"}), (200, {"running": False, "exit": 5})]
letters.clear()
check("刚开机审批那关还没好就再送；已经在跑的只接着听", (M.exec("sandbox", "x")["exit"], [p for p, *_ in letters]), (5, ["/sandbox/exec"] * 2 + ["/sandbox/output"] * 2))
answers[:] = [(200, {"running": True, "at": 0}), (404, {"error": "no such run"})]
check("里面的沙箱重新起过：说断了", M.exec("sandbox", "x").get("lost"))
answers[:] = [(200, {"stopped": True})]
check("停得下", (M.stop_command("sandbox", "r3"), letters[-1][0], letters[-1][2]), (True, "/sandbox/stop", {"run_id": "r3"}))
M.is_up = lambda cell: False
check("睡着就没有在跑的：不为了停它叫醒机器", (M.stop_command("sandbox", "r3"), len(answers)), (False, 0))
M.is_up = lambda cell: True

# ---- 主人定的规矩：先交给里面那一关，它认了才送信
NEW = {"default": "approve-for-me", "caller:main-agent": "ask"}
rules.carried.set({"levels": NEW, "grant": "a" * 64})
believed[:] = [{"default": "approve-for-me"}, NEW]
letters.clear(), approvals.clear()
answers[:] = [(200, {"running": True, "at": 0}), (200, {"running": False, "exit": 0})]
M.exec("sandbox", "x")
handed = [json.loads(line) for line in (TMP / "rules").read_text().splitlines()]
check("等级和这次的批准一起带过去，等它认了才送；接着听时不再带", (handed, believed, approvals), ([rules.carried.get()], [NEW], ["41", None]))
(TMP / "broken").touch()
letters.clear()
believed[:] = [NEW]
listening._REJOIN_S, listening.time.sleep = 0.2, lambda s: None
check("规矩写不进去：不送，照实说", ("规矩没写进去" in M.exec("sandbox", "x")["error"], letters), (True, []))
(TMP / "broken").unlink()
answers[:] = [(200, {"bob_reply": "好"}), (200, {"inbox": []})]
(TMP / "rules").unlink()
check("问同伴也先交规矩；只是看一眼不用", (M.ask_edge("/ask-bob", {"text": "q"}), M.ask_edge("/inbox", None), len((TMP / "rules").read_text().splitlines())),
      ({"bob_reply": "好"}, {"inbox": []}, 1))
rules.carried.set(None)
hatchos.LOGIN_AGENT = f":{edge.server_port}"
answers[:] = [(404, {"error": "entry_not_found"})]
check("代登录找的是另一间，不给它入口的口令", (M.fill_login("x.com")["error"], letters[-1]), ("entry_not_found", (f":{edge.server_port}/fill"[6:], None, {"label": "x.com"})))

# ---- 文件：在里面那间沙箱里做
ran.clear()
M.files("sandbox").list_dir("workspace")
check("看文件是进沙箱那间看的，不是在外面这台", all("docker exec hatch-sandbox" in a[2] for _, a, _ in ran), True)

# ---- 记忆：先给一份只读的临时凭证
lent = []
hatchos.files_client.home.lend = lambda: lent.append(1) or {"expires_at": time.time() + 12 * 3600, "session_token": "s"}
found = {"results": [{"path": "notes/car.md", "lines": [1, 1], "text": "x", "score": 0.9}]}
answers[:] = [(200, found), (200, found)]
M.search_memory("车", 3, "memory", 6)
M.search_memory("车", 3, "memory", 6)
check("凭证够用就不重发", (len(lent), letters[-1][0]), (1, "/memory/search"))
M._lent_until = time.time() + 3600
answers[:] = [(503, {"error": "正在建索引，还剩 9 个文件"})]
try:
    M.search_memory("车", 3, "memory", 6)
    check("索引还没好：原话说出来", False)
except Unavailable as exc:
    check("快到期先换一份；索引还没好：原话说出来", (len(lent), str(exc)), (2, "正在建索引，还剩 9 个文件"))

# ---- 机器：不在这里建、删、复制
M.info = lambda cell, timeout=20: None
check("机器没了：说清楚，不悄悄另建一台", "up.sh" in (M.start("sandbox") or ""))
check("没装好就选不了", "未配置" in M.missing())
check("不许在这里删", "不能" in M.destroy("sandbox"))
try:
    M.parse_checkpoint("")
    check("不能复制，先说清楚", False)
except ValueError as exc:
    check("不能复制，先说清楚", "不能复制" in str(exc))

# ---- Agent 那边认得这一端
E = "hatch_cloud"
check("端名找得到它，不落到别的端", (providers.machine_of.__name__, type(providers.cloud(E)).__name__), ("machine_of", "HatchOSInSprites"))
check("几处名单一致", (sorted(card_rules.OUTSIDE), set(providers.CLOUD) <= set(computes.LABEL), areas.OF_ENV[E]), (sorted(providers.CLOUD), True, E))
check("批文分端，卡上写明在哪", (card_rules.place_of(vmops.content_of("sandbox_exec", {"cmd": "ls"}, E)), vmops.content_of("sandbox_exec", {"cmd": "ls"}, E) != vmops.content_of("sandbox_exec", {"cmd": "ls"}, "cloud")), (E, True))

# ---- 同伴和代登录跟着对话走
hatch.cells.wake_cloud = lambda end: woken.append(end)
hatch.cells.ensure_awake = lambda cell: woken.append(cell)
hatch._cut_off = lambda peers: "断开了" if "alice" in peers else None
hatch.handover.write = lambda: woken.append("规矩")
hatch.edge_client.request = lambda path, body, main_agent, timeout: {"from": "mac"}
M.ask_edge = lambda path, body, timeout: {"from": "sprites"}
providers.cloud = lambda end: M if end == E else type("Other", (), {"whole_hatchos": False})
for end, want in ((E, [None, {"from": "sprites"}, [E, "规矩"]]), ("microvm", [None, {"from": "mac"}, ["peer-bob"]]), ("sandbox", [None, {"from": "mac"}, ["peer-bob"]])):
    woken = []
    computes.current = lambda end=end: end
    check(f"{end}：找对那一套", [hatch.ready("bob"), hatch.ask("/ask-bob", {}), woken], want)
computes.current = lambda: E
check("主人断开的同伴，那台机器上也不许用", hatch.ready("bob", "alice"), "断开了")


def lost():
    raise RuntimeError("库连不上")


computes.current = lost
check("查不到在哪一端：不做，不猜", (hatch.ready("bob"), "error" in hatch.ask("/ask-bob", {})), (hatch.UNKNOWN, True))

print("失败", BAD, flush=True)
os._exit(bool(BAD))
