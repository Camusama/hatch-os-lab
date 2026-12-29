#!/usr/bin/env python3
"""host services 的教学版实现：推理（假的）+ 安全检查（假的）。

对照原图：host services 只接受 Sentinel 放行的请求 —— 在网络层面，
本服务只和 sentinel 同属 hostzone 网络，其他谁也连不上它。
"""
from http.server import ThreadingHTTPServer

from httpjson import JsonHandler


class Handler(JsonHandler):
    def do_GET(self):
        self.send_json(200, {"service": "hostsvc", "ok": True})

    def do_POST(self):
        data = self.read_json()
        if self.path == "/infer":
            text = data.get("text", "")
            self.send_json(200, {"reply": f"[模拟推理] 关于「{text}」：这是 host services 返回的假推理结果，真系统里这里是大模型。"})
        elif self.path == "/safety":
            self.send_json(200, {"ok": True, "note": "模拟安全检查通过"})
        else:
            self.send_json(404, {"error": "not found"})


if __name__ == "__main__":
    print("hostsvc up", flush=True)
    ThreadingHTTPServer(("0.0.0.0", 8003), Handler).serve_forever()
