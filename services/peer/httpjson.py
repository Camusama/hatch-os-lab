"""各服务共用的 HTTP 底座：收 JSON、回 JSON（仅用 Python 标准库）。

每个服务各带一份相同的本文件（各自独立构建镜像，和 transport.py 同一做法），
agent-backend/tests/contract_tests.py 比对，改动时一起改。
"""
import json
from http.server import BaseHTTPRequestHandler


class JsonHandler(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        """不要自带的访问日志：该记什么由各服务自己决定。"""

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
