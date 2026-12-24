#!/usr/bin/env python3
"""host services 的教学版实现：推理（假的）+ 安全检查（假的）。

对照原图：host services 只接受 Sentinel 放行的请求 —— 在网络层面，
本服务只和 sentinel 同属 hostzone 网络，其他谁也连不上它。
"""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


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
        self._json(200, {"service": "hostsvc", "ok": True})

    def do_POST(self):
        data = self._body()
        if self.path == "/infer":
            text = data.get("text", "")
            self._json(200, {"reply": f"[模拟推理] 关于「{text}」：这是 host services 返回的假推理结果，真系统里这里是大模型。"})
        elif self.path == "/safety":
            self._json(200, {"ok": True, "note": "模拟安全检查通过"})
        else:
            self._json(404, {"error": "not found"})


if __name__ == "__main__":
    print("hostsvc up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8003), H).serve_forever()
