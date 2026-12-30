#!/usr/bin/env python3
"""真栈演练：和内部测试同伴 carol 走完一段关系，再走一段新的。只用 carol 和 alice，不给真人发任何东西。

    先：控制面带 CONTROLPLANE_TEST_PEERS=carol 启动；docker compose --profile peer-drill up -d peer-carol
    再：set -a; . ./.env; set +a; python3 tools/peer_lifecycle_drill.py

邀请 → 短码核对（先故意填错一次）→ 双方确认 → 激活 → 问一句、发一条 → 结束 → 旧票据被拒 → 重新邀请代次 +1。
结束时把关系也结束掉。票面值和口令不打印。
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

import peer_side

EDGE = os.environ.get("EDGE_URL", "http://127.0.0.1:18088")
TOKEN = {"X-Main-Agent-Token": os.environ["MAIN_AGENT_TOKEN"], "Content-Type": "application/json"}
DOCKER = {**os.environ, "DOCKER_HOST": os.environ.get(
    "DOCKER_HOST", f"unix://{os.path.expanduser('~')}/.colima-hatch/default/docker.sock")}
LINK = "carol-link"
BAD = 0


def step(name, ok, shown=""):
    global BAD
    BAD += not ok
    print(f"{'过  ' if ok else '不过'}  {name}  {shown}", flush=True)


def http(url, body=None):
    req = urllib.request.Request(url, headers=TOKEN, data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def owner(action, **body):
    return http(f"{peer_side.URL}/connections/{LINK}/{action}", body)


def now(link=LINK):
    return next(c for c in http(peer_side.URL + "/connections")[1]["connections"] if c["id"] == link)


def seen():
    c = now()
    return {"generation": c["generation"], "version": c["version"]}


def in_edge(path, body):
    """authd 的使用面只在可信网里，借 edge 容器的位置去问。正文走标准输入，不上命令行。"""
    code = ("import sys,urllib.request;print(urllib.request.urlopen(urllib.request.Request("
            f"'http://authd:8001{path}',data=sys.stdin.buffer.read())).read().decode())")
    out = subprocess.run(["docker", "exec", "-i", "hatch-edge", "python3", "-c", code], env=DOCKER,
                         input=json.dumps(body).encode(), capture_output=True, timeout=20, check=True)
    return json.loads(out.stdout)


def ask():
    return http(EDGE + "/ask-carol", {"text": "生命周期演练：在吗"})


def ask_until_ok():
    """激活后 sentinel 最多 5 秒才刷新到新权限。"""
    for _ in range(10):
        code, answer = ask()
        if code == 200:
            break
        time.sleep(1)
    return code, answer


def connect(wrong_first=False):
    code, invite = owner("invite")
    step("邀请", code == 200, f"第 {invite.get('generation')} 代，{invite.get('status')}")
    peer, theirs = peer_side.accept(invite["invite"])
    mine = now()["code"]
    step("短码：两边各自算出的一样", mine == theirs, f"{mine} / {theirs}")
    if wrong_first:
        bad = f"{(int(theirs.replace(' ', '')) + 1) % 1000000:06d}"
        code, answer = owner("confirm", generation=invite["generation"], code=bad)
        step("填错短码：不许激活", (code, now()["status"]) == (409, "pending"), answer)
        try:
            peer_side.accept(invite["invite"])
            step("同一封邀请用第二次：拒绝", False)
        except peer_side.Refused as refused:
            step("同一封邀请用第二次：拒绝", True, refused)
    peer_side.confirm(peer, mine)
    step("只有一方确认：还没激活", now()["status"] == "pending", now()["confirmed"])
    code, after = owner("confirm", generation=invite["generation"], code=theirs)
    step("双方都确认：激活", after.get("status") == "active", f"第 {after.get('generation')} 代")
    return after["generation"]


def send_to_alice():
    text = f"生命周期演练 {int(time.time())}"
    _, prop = http(EDGE + "/propose-carol", {"payload": text, "to": "alice"})
    code, sent = http(EDGE + "/send-carol", {"payload": text, "to": "alice", "approval_hash": prop.get("hash")})
    got = http(EDGE + "/received-alice")[1].get("received", [])
    step("carol 发一条消息给 alice，收件记录里有", code == 200 and any(m["payload"] == text for m in got), sent)


def main():
    if now()["status"] not in ("none", "ended"):
        raise SystemExit("carol 现在有没结束的关系，先结束它")
    first = connect(wrong_first=True)
    code, answer = ask_until_ok()
    step("加密问答", code == 200, answer)
    send_to_alice()
    ticket = owner("ticket")[1]
    step("结束前票有效", in_edge("/verify-ticket", ticket)["valid"], f"票面代次 {ticket['generation']}")
    before = seen()
    step("旧版本号结束不了", owner("end", **{**before, "version": before["version"] - 1})[0] == 409)
    step("被邀方结束", peer_side.end("carol")["status"] == "ended", now()["end_reason"])
    step("旧票据被拒", not in_edge("/verify-ticket", ticket)["valid"], f"离到期还有 {ticket['exp'] - int(time.time())} 秒")
    code, answer = ask()
    step("结束后问不了", code == 403, answer)
    second = connect()
    step("重新邀请代次 +1", second == first + 1, f"{first} → {second}")
    step("上一代的票在新一代里仍被拒", not in_edge("/verify-ticket", ticket)["valid"]
         and not in_edge("/verify-ticket", {**ticket, "generation": second})["valid"],
         f"离到期还有 {ticket['exp'] - int(time.time())} 秒")
    code, answer = owner("end", **before)
    step("迟到的旧「断开」断不掉新关系", (code, now()["status"]) == (409, "active"), answer)
    code, answer = ask_until_ok()
    step("新一代问答", code == 200, answer)
    step("演练收尾：结束", owner("end", **seen())[1].get("status") == "ended")
    print("失败", BAD)
    return bool(BAD)


if __name__ == "__main__":
    sys.exit(main())
