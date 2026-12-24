#!/usr/bin/env python3
"""hatch-authd 的教学版实现（仅用 Python 标准库）。

职责对照原图 Secure Credential Storage：
- 独占保存每个连接的 secret（只存在于本服务自己的卷 /secrets 里）
- 只提供两个操作：/sign（用密钥算证明）和 /verify（验证明）
- 故意不提供任何“读出密钥”的接口 —— 这正是“用，而不是读”
"""
import hashlib
import hmac
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

SECRET_PATH = "/secrets/peer.key"
os.makedirs("/secrets", exist_ok=True)
if not os.path.exists(SECRET_PATH):
    with open(SECRET_PATH, "wb") as f:
        f.write(os.urandom(32))
with open(SECRET_PATH, "rb") as f:
    SECRET = f.read()

FINGERPRINT = hashlib.sha256(SECRET).hexdigest()[:12]


def sign(payload: str) -> str:
    return hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        n = int(self.headers.get("Content-Length", 0))
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        if self.path == "/health":
            self._json(200, {"service": "authd", "ok": True})
        elif self.path == "/info":
            # 只给指纹（用来核对“还是同一把钥匙”），永不给出密钥本身
            self._json(200, {"service": "authd", "secret_fingerprint": FINGERPRINT})
        else:
            self._json(404, {"error": "no such operation; authd only signs and verifies"})

    def do_POST(self):
        data = self._body()
        if self.path == "/sign":
            self._json(200, {"proof": sign(data.get("payload", ""))})
        elif self.path == "/verify":
            ok = hmac.compare_digest(sign(data.get("payload", "")), data.get("proof", ""))
            self._json(200, {"valid": ok})
        else:
            self._json(404, {"error": "no such operation"})


if __name__ == "__main__":
    print(f"authd up, secret fingerprint={FINGERPRINT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8001), H).serve_forever()
