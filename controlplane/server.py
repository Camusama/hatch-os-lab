#!/usr/bin/env python3
"""控制面（Muse 后端的教学版）：跑在宿主机上，不在 compose 里。

对照原图 Muse 后端：
- 只管连接的元数据：谁连着谁、状态、发过多少张票——永不接触消息内容
  （本文件没有任何读消息的接口；注册表与日志里只有连接名、时间、计数）
- 发准入票：票据由 authd 铸（钥匙不出 authd），控制面只做登记与转交
- 隔离（quarantine）：把连接在 authd 里撤销，整条链即刻失效；恢复同理
- 唤醒/调度 VM 不在这里：那是宿主机上 docker compose 的事，控制面只记状态

与 authd 的通道：只走宿主机回环上的管理面（127.0.0.1:18081 + 管理口令），
和用户本人客户端直写安全盒是同一条信任通道。

用法：VAULT_ADMIN_TOKEN=... python3 controlplane/server.py（监听 127.0.0.1:19090）
"""
import json
import os
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ADMIN = "http://127.0.0.1:18081"
TOKEN = os.environ.get("VAULT_ADMIN_TOKEN", "")
REGISTRY_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "registry.json")
# 动作 → (authd 上的入口, 办成后注册表里的状态)
SWITCHES = {"quarantine": ("/admin/connections/revoke", "quarantined"),
            "restore": ("/admin/connections/restore", "active")}


def load_registry():
    if os.path.exists(REGISTRY_PATH):
        with open(REGISTRY_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"connections": []}


def save_registry(registry):
    tmp = REGISTRY_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(registry, f, ensure_ascii=False, indent=2)
    os.replace(tmp, REGISTRY_PATH)


def authd(path, obj):
    req = urllib.request.Request(
        ADMIN + path, data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json", "X-Admin-Token": TOKEN})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def find(registry, connection):
    return next((c for c in registry["connections"] if c["id"] == connection), None)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, _fmt, *_args):
        # 只记方法与路径，不记请求体：日志里永远不会有消息内容
        print(f"cp {self.command} {self.path}", flush=True)

    def send_json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json(self):
        length = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(length) or b"{}")

    def do_GET(self):
        if self.path == "/connections":
            self.send_json(200, load_registry())
        elif self.path == "/health":
            self.send_json(200, {"service": "control-plane", "ok": True})
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        data = self.read_json()
        if self.path == "/connections":
            self._register(data)
        elif self.path.startswith("/connections/"):
            parts = self.path.split("/")   # /connections/<连接名>/<动作>
            self._act(parts[2], parts[3] if len(parts) > 3 else "")
        else:
            self.send_json(404, {"error": "not found"})

    def _register(self, data):
        registry = load_registry()
        connection = data.get("connection", "")
        if not connection or find(registry, connection):
            self.send_json(400, {"error": "connection required or already registered"})
            return
        record = {"id": connection, "peers": data.get("peers", []),
                  "status": "active", "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                  "tickets_issued": 0}
        registry["connections"].append(record)
        save_registry(registry)
        self.send_json(200, record)

    def _act(self, connection, action):
        """发票 / 隔离 / 恢复：先让 authd 真的办成，再改注册表。"""
        registry = load_registry()
        record = find(registry, connection)
        if record is None:
            self.send_json(404, {"error": "unknown connection"})
            return
        if action != "ticket" and action not in SWITCHES:
            self.send_json(404, {"error": "unknown action"})
            return
        try:
            if action == "ticket":
                answer = authd("/admin/connections/ticket", {"connection": connection})
                record["tickets_issued"] += 1   # 票面值只转交，不落注册表
            else:
                path, status = SWITCHES[action]
                authd(path, {"connection": connection})
                record["status"] = status
                answer = {"connection": connection, "status": status}
            save_registry(registry)
            self.send_json(200, answer)
        except Exception as e:
            self.send_json(502, {"error": f"authd admin unreachable or refused: {e}"})


if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("VAULT_ADMIN_TOKEN 未设置：控制面需要它才能跟 authd 管理面说话")
    print("control-plane up on 127.0.0.1:19090", flush=True)
    ThreadingHTTPServer(("127.0.0.1", 19090), Handler).serve_forever()
