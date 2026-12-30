# 代替 edge 收信：先落盘再回话；编号见过就回收到、不重复记（和真实收方同一条规矩）
import json, os
from http.server import BaseHTTPRequestHandler, HTTPServer
LOG = "/mail/received.log"
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def out(self, code, obj):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def rows(self): return [json.loads(x) for x in open(LOG)] if os.path.exists(LOG) else []
    def do_GET(self): self.out(200, {"ok": True} if self.path == "/health" else {"received": self.rows()})
    def do_POST(self):
        m = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        dup = any(r["id"] == m["id"] for r in self.rows())
        with open("/mail/requests.log", "a") as f: f.write(m["id"] + "\n")
        if not dup:
            with open(LOG, "a") as f: f.write(json.dumps(m) + "\n"); f.flush(); os.fsync(f.fileno())
        self.out(200, {"received": True, "duplicate": dup})
HTTPServer(("0.0.0.0", 8006), H).serve_forever()
