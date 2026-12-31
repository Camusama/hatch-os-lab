"""B16、B18 检查用的假文件服务：答法和真的一样（services/fileserver/files.py），内容在内存里。写只登记不改，每次都从同一份开始。"""
import hashlib, json, os, threading, urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def _listing(files, path):
    under = path.strip("/.") + "/" if path.strip("/.") else ""
    names = sorted({k[len(under):].split("/")[0] + ("/" if "/" in k[len(under):] else "") for k in files if k.startswith(under)})
    return {"entries": names, "items": [{"name": n.rstrip("/"), "type": "dir" if n.endswith("/") else "file",
                                         "size": 0 if n.endswith("/") else len(files[under + n].encode())} for n in names]}


def start(files, written=None):
    """起服务，并让后端的文件客户端都连到它。written 给了就把写过的 (路径, 内容) 记进去。"""
    class Home(BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def reply(self, code, body):
            b = body.encode() if isinstance(body, str) else json.dumps(body).encode()
            self.send_response(code); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

        def do_GET(self):
            u = urllib.parse.urlparse(self.path); p = urllib.parse.parse_qs(u.query).get("path", [""])[0]
            if u.path == "/sandbox/skills": self.reply(200, {"skills": [{"name": "weather.py", "bytes": 900}]})
            elif u.path == "/list": self.reply(200, _listing(files, p))
            elif p not in files: self.reply(404, {"error": "not a file"})
            elif u.path == "/file": self.reply(200, {"path": p, "size": len(files[p].encode()), "sha256": hashlib.sha256(files[p].encode()).hexdigest(),
                                                     "truncated": False, "binary": False, "content": files[p]})
            else: self.reply(200, files[p])

        def do_POST(self):
            d = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path != "/write": return self.reply(200, {})   # 动手前记一版之类的
            if written is not None: written.append((d["path"], d["content"]))
            self.reply(200, {"path": d["path"], "sha256": hashlib.sha256(d["content"].encode()).hexdigest()})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Home); threading.Thread(target=srv.serve_forever, daemon=True).start()
    os.environ["HOME_API_URL"] = os.environ["EDGE_URL"] = f"http://127.0.0.1:{srv.server_port}"
