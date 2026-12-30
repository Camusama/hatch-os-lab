#!/usr/bin/env python3
"""Edge + Peer Transport 的教学版实现（进程名对照原图 ingress-rev-proxy）。

对照原图：
- 是这台“VM”唯一的对外入口：compose 里只有它把端口发布到宿主机
- 它自己不做信任决定：投递前先请 authd 对内容签名（sign），
  收方再请 authd 验明（verify）；edge 本人不持有任何连接密钥
- 对应用层（宿主机上的编排层）提供 /chat（进 runtime）、/ask-bob（进 peer）、
  /sandbox/* 与 /home/checkpoints*（经 sentinel 审过才执行）等入口。除了健康检查和
  sentinel 的投递，都要主 agent 口令：两个 peer 也够得着这个端口

本文件只装路由；怎么调上游在 upstream.py，和 peer 的加密会话在 peer_session.py。
"""
import hmac
import os
import re
import urllib.parse
from http.server import ThreadingHTTPServer

import peer_session
from httpjson import JsonHandler
from upstream import LOGINAGENT, PEERS, RUNTIME, UpstreamDenied, ask_sentinel, call, sign

DELIVER_TOKEN = os.environ.get("EDGE_DELIVER_TOKEN", "")   # 只有 sentinel 持有，见 _deliver
MAIN_AGENT_TOKEN = os.environ.get("MAIN_AGENT_TOKEN", "")
TRANSPORT_ON = os.environ.get("EDGE_TRANSPORT") == "1"
CHECKPOINT_ROUTE = re.compile(r"^/(sandbox|home)/checkpoints(?:/([A-Za-z0-9-]+)(/restore)?)?$")
# (方法, 路径带编号, 路径以 /restore 结尾) → 检查点动作
CHECKPOINT_VERBS = {("GET", False, False): "list", ("POST", False, False): "create",
                    ("POST", True, True): "restore", ("DELETE", True, False): "delete"}
PEER_TIMEOUT_S = 20   # 提议要等审查、发送要等投递，逐跳时限见 sentinel 的 forward.py
CHECKPOINT_TIMEOUT_S = 130   # 比 sentinel 等上游的 120 秒长，让里层先报超时
# 主 agent 专属的沙箱路由 → 送到 sentinel 受审的动作名
SANDBOX_READS = {f"/sandbox/{what}": f"sandbox_{what}"
                 for what in ("skills", "journal", "sessions", "processes")}
SANDBOX_WRITES = {"/sandbox/exec": "sandbox_exec",
                  "/sandbox/skills": "sandbox_skill_save",
                  "/sandbox/skills/run": "sandbox_skill_run"}


def token_matches(given, expected):
    """常量时间比较；没配口令 = 一律不通过。"""
    return bool(expected) and hmac.compare_digest((given or "").encode(), expected.encode())


def exec_timeout(payload):
    """命令自己的时限，口径与 sandbox 的 run_command 一致：默认 15，夹在 1–120 秒。"""
    try:
        return max(1, min(int(payload.get("timeout", 15)), 120))
    except (TypeError, ValueError):
        return 15


class Handler(JsonHandler):
    def do_GET(self):
        self._take_env()
        if self._checkpoints("GET"):
            return
        if self.path == "/health":
            self.send_json(200, {"service": "edge", "ok": True})
        elif self.path in SANDBOX_READS:
            if self._is_main_agent():
                self._relay(lambda: self._ask_to_act(SANDBOX_READS[self.path], {}))
        elif self.path == "/status":
            if self._is_main_agent():
                self._fetch(lambda: ask_sentinel("/status"))
        elif self.path in ("/policy", "/audit"):
            # 同伴和 edge 同网，不验口令的话它也读得到；收件箱同理
            if self._is_main_agent():
                self._fetch(lambda: ask_sentinel(self.path))
        elif self.path == "/inbox":
            if self._is_main_agent():
                self._fetch(lambda: call(RUNTIME + "/inbox"))
        elif self.path == "/loginagent-health":
            self._fetch(lambda: call(LOGINAGENT + "/health"))
        elif self.path.startswith("/received-"):
            self._received(self.path.removeprefix("/received-"))
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        self._take_env()
        data = self.read_json()
        if self._checkpoints("POST", data):
            return
        if self.path == "/chat":
            if self._is_main_agent():
                self._relay(lambda: call(RUNTIME + "/chat", data))
        elif self.path.startswith(("/ask-", "/propose-", "/send-")):
            self._to_peer(data)
        elif self.path == "/human-decision":
            # 审批卡的决定从主 agent 通道进来，edge 带自己的口令转给 sentinel。
            # 注意：peer 与 edge 同在 peerzone，网络层它够得着这个入口，
            # 所以必须验主 agent 口令（只有 VM 外的主 agent 持有；
            # 真系统靠 cgroup/进程身份钉死调用方，这里用口令是已声明的简化）。
            if self._is_main_agent():
                self._relay(lambda: ask_sentinel("/human-decision", data))
        elif self.path.startswith("/sandbox"):
            self._sandbox_write(data)
        elif self.path == "/deliver":
            self._deliver(data)
        else:
            self.send_json(404, {"error": "not found"})

    def do_DELETE(self):
        self._take_env()
        if not self._checkpoints("DELETE"):
            self.send_json(404, {"error": "not found"})

    # ---------- 各路由共用 ----------

    def _relay(self, ask_upstream):
        """调上游并回它的结果；上游明确拒绝时，状态码和内容原样透传。"""
        try:
            self.send_json(200, ask_upstream())
        except UpstreamDenied as denied:
            self.send_json(denied.code, denied.body)
        except Exception as e:
            self.send_json(502, {"error": str(e)})

    def _fetch(self, ask_upstream):
        """只读查看类的路由：上游出任何错（含明确拒绝）都算 502。"""
        try:
            self.send_json(200, ask_upstream())
        except Exception as e:
            self.send_json(502, {"error": str(e)})

    def _is_main_agent(self):
        """主 agent 专属的路由先过这里；不是就回 403 并返回 False。"""
        if token_matches(self.headers.get("X-Main-Agent-Token"), MAIN_AGENT_TOKEN):
            return True
        self.send_json(403, {"error": "main-agent token required"})
        return False

    def _take_env(self):
        """/sandbox/* 可带 ?env=fork-<id> 选目标沙箱，不带就是 main。
        这里只摘出来转交，合不合法由 sentinel 查 forks 表判定。"""
        self.env = "main"
        if self.path.startswith("/sandbox/"):
            self.path, _, query = self.path.partition("?")
            self.env = urllib.parse.parse_qs(
                query, keep_blank_values=True).get("env", ["main"])[0]

    def _ask_to_act(self, action, payload, timeout=10):
        """请 sentinel 裁决并执行一个动作。"""
        return ask_sentinel("/call", {"action": action, "env": self.env, "payload": payload,
                                       "approval": self.headers.get("X-Approval-Id")}, timeout)

    # ---------- 各路由 ----------

    def _checkpoints(self, method, data=None):
        """/sandbox/checkpoints* 与 /home/checkpoints*：主 agent 专属，经
        sentinel 转发。不是这类路径（或方法不对）返回 False，交回原路由。"""
        route = CHECKPOINT_ROUTE.match(self.path)
        if not route:
            return False
        target, checkpoint_id, restore = route.groups()
        verb = CHECKPOINT_VERBS.get((method, bool(checkpoint_id), bool(restore)))
        if not verb:
            return False
        if self._is_main_agent():
            payload = ({"checkpoint_id": checkpoint_id} if checkpoint_id
                       else {"name": (data or {}).get("name", "")})
            self._relay(lambda: self._ask_to_act(f"{target}_checkpoint_{verb}", payload,
                                                 CHECKPOINT_TIMEOUT_S))
        return True

    def _received(self, name):
        """某个 peer 的收件记录，同样主 agent 专属。"""
        if not self._is_main_agent():
            return
        if name not in PEERS:
            self.send_json(404, {"error": f"unknown peer {name}"})
            return
        self._fetch(lambda: call(PEERS[name] + "/received"))

    def _to_peer(self, data):
        """/ask-bob、/propose-alice 这类：按名字路由到对应的 peer cell。
        主 agent 专属：edge 同时接着两个 peer 的网，不验口令，一个就能借另一个的入口说话。"""
        if not self._is_main_agent():
            return
        action, name = self.path[1:].split("-", 1)
        if name not in PEERS:
            self.send_json(404, {"error": f"unknown peer {name}"})
        elif action == "ask" and TRANSPORT_ON:
            # 问答走 Peer Transport：握手（票+证明）后全程密文帧
            self._relay(lambda: peer_session.ask(name, data.get("text", "")))
        else:
            self._relay(lambda: call(f"{PEERS[name]}/{action}", data, PEER_TIMEOUT_S))

    def _sandbox_write(self, data):
        """主 agent 专属：token 不对连 sentinel 的门都摸不到。"""
        if not self._is_main_agent():
            return
        action = SANDBOX_WRITES.get(self.path)
        if not action:
            self.send_json(404, {"error": "unknown sandbox route"})
            return
        # 比 sentinel 等 sandbox 的时间再多 5 秒（逐跳时限见 sentinel 的 forward.py）
        self._relay(lambda: self._ask_to_act(action, data, exec_timeout(data) + 10))

    def _deliver(self, data):
        """内部投递。只认 sentinel：peer 与 edge 同网，不验的话它能跳过审批直接投递、还能冒名。"""
        if not token_matches(self.headers.get("X-Deliver-Token"), DELIVER_TOKEN):
            self.send_json(403, {"error": "deliver only via sentinel"})
            return
        self._relay(lambda: self._sign_and_deliver(data))

    @staticmethod
    def _sign_and_deliver(data):
        """先请 authd 用发送方那条连接的钥匙签名；收方（runtime 或另一个 peer）会再向 authd 验一次。
        to=user 进 runtime 的 mailbox；to=<peer> 经这里中转到那个 peer，peer 之间永远不直连。"""
        payload, sender, to = data.get("payload", ""), data["from"], data.get("to", "user")
        connection, message_id = f"{sender}-link", data.get("message_id")   # 编号原样带给收方，去重靠它
        proof = sign(payload, connection)
        if to == "user":
            call(RUNTIME + "/inbox",
                 {"payload": payload, "proof": proof, "connection": connection, "from": sender,
                  "message_id": message_id})
        elif to in PEERS:
            call(PEERS[to] + "/deliver", {"payload": payload, "proof": proof, "from": sender,
                                          "message_id": message_id})
        else:
            raise UpstreamDenied(404, {"error": f"unknown target {to}"})
        return {"receipt": "delivered-with-valid-proof", "proof": proof[:16] + "…"}


if __name__ == "__main__":
    print("edge up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8006), Handler).serve_forever()
