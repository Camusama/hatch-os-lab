#!/usr/bin/env python3
"""真栈演练：和内部测试同伴 carol 走完一段关系，再走一段新的。只用 carol 和 alice，不给真人发任何东西。

    先：控制面带 CONTROLPLANE_TEST_PEERS=carol 启动；docker compose --profile peer-drill up -d peer-carol
    再：set -a; . ./.env; set +a; python3 tools/peer_lifecycle_drill.py

邀请 → 短码核对（先故意填错一次）→ 双方确认 → 激活 → 问一句、发一条 → 结束 → 旧票据被拒 → 重新邀请代次 +1，
上一代的票和会话都被拒 → 再各开一段，验过期的邀请、错 3 次作废。结束时把关系也结束掉。票面值和口令不打印。
过期那步不等 7 天：把注册表里 carol 这一行的到期时间改到过去，其余照走。
"""
import json
import os
import pathlib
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
STATE = pathlib.Path(os.environ.get("CONTROLPLANE_STATE") or
                     pathlib.Path(__file__).resolve().parents[1] / "controlplane/state/registry.json")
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


class HeldSession:
    """在 edge 容器里另握一次手，把这条会话一直拿着：换代之后再用它说话，看 peer 认不认。
    绕过 edge 自己「换代就丢掉旧会话」那一层，考的是 peer 那一层。"""
    CODE = """
import sys, peer_session as p
p._handshake("carol")
for _ in sys.stdin:
    try:
        print("答了" if p._exchange("carol", "旧会话还能用吗") else "空", flush=True)
    except Exception as e:
        print("没有回应", type(e).__name__, flush=True)
"""

    def __init__(self):
        self.proc = subprocess.Popen(["docker", "exec", "-i", "hatch-edge", "python3", "-c", self.CODE], env=DOCKER,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

    def say(self):
        self.proc.stdin.write("\n")
        self.proc.stdin.flush()
        return self.proc.stdout.readline().strip()

    def close(self):
        self.proc.stdin.close()
        self.proc.wait(timeout=10)


def refused(call, *args):
    """被邀方这一步该被拒：返回 (拒了没有, 原因)。"""
    try:
        call(*args)
        return False, "没有被拒"
    except peer_side.Refused as reason:
        return True, str(reason)


def expired_invite():
    _, invite = owner("invite")
    state = json.loads(STATE.read_text())
    for record in state["connections"]:
        if record["id"] == LINK:
            record["expires_at"] = int(time.time()) - 1
    fresh = STATE.with_suffix(".drill")
    fresh.touch(0o600)
    fresh.write_text(json.dumps(state, ensure_ascii=False, indent=2))
    os.replace(fresh, STATE)
    step("过期的邀请：接受被拒", *refused(peer_side.accept, invite["invite"]))
    step("过期的邀请：算已结束", (now()["status"], now()["end_reason"]) == ("ended", "invite_expired"),
         f"第 {now()['generation']} 代")


def three_wrong_codes():
    _, invite = owner("invite")
    _, theirs = peer_side.accept(invite["invite"])
    bad = f"{(int(theirs.replace(' ', '')) + 1) % 1000000:06d}"
    said = [owner("confirm", generation=invite["generation"], code=bad)[1].get("error") for _ in range(3)]
    step("错 3 次：这次邀请作废", said == ["code_mismatch"] * 2 + ["code_mismatch_ended"]
         and (now()["status"], now()["end_reason"]) == ("ended", "code_mismatch"), said)
    code, answer = owner("confirm", generation=invite["generation"], code=theirs)
    step("作废之后再填对的也没用", (code, now()["status"]) == (409, "ended"), answer)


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
        step("同一封邀请用第二次：拒绝", *refused(peer_side.accept, invite["invite"]))
    peer_side.confirm(peer, mine)
    step("只有一方确认：还没激活", now()["status"] == "pending", now()["confirmed"])
    code, after = owner("confirm", generation=invite["generation"], code=theirs)
    step("双方都确认：激活", after.get("status") == "active", f"第 {after.get('generation')} 代")
    return after["generation"]


def received(text):
    return sum(m["payload"] == text for m in http(EDGE + "/received-alice")[1].get("received", []))


def send_to_alice():
    text = "周末天气不错，要不要一起去公园走走？"   # 平常话：带一串数字会被审查当成验证码扣下
    before = received(text)
    _, prop = http(EDGE + "/propose-carol", {"payload": text, "to": "alice"})
    code, sent = http(EDGE + "/send-carol", {"payload": text, "to": "alice", "approval_hash": prop.get("hash")})
    step("carol 发一条消息给 alice，收件记录里多出一条", code == 200 and received(text) == before + 1,
         f"审查 {prop.get('decision')}，{sent}")


def main():
    if now()["status"] not in ("none", "ended"):
        raise SystemExit("carol 现在有没结束的关系，先结束它")
    first = connect(wrong_first=True)
    code, answer = ask_until_ok()
    step("加密问答", code == 200, answer)
    send_to_alice()
    held = HeldSession()
    step("另握一条会话，第一代里能用", held.say() == "答了")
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
    said = held.say()
    step("上一代的会话在新一代里：peer 不回应", said.startswith("没有回应"), said)
    held.close()
    step("第二代结束", owner("end", **seen())[1].get("status") == "ended")
    expired_invite()
    three_wrong_codes()
    print("失败", BAD)
    return bool(BAD)


if __name__ == "__main__":
    sys.exit(main())
