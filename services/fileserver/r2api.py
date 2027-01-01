"""文件服务：跑在 Mac 上的一个小进程，机器全关着也在。管两样东西：

  你的文件        人设、记忆、备忘、说明书型技能。直接存在 Cloudflare R2，一个文件一个对象，不挂进任何跑命令的机器
  家目录的盘      E2B、HatchOS VM 的 ~ 各是 R2 上的一块盘；这里只管盘归哪台机器用、发临时凭证，见 homedisks.py

机器里的文件不经过这里。各听一个只在本机回环的口，都要口令。增删改查和历史版本见 filesapi.py，另有：
  GET  /read ?path=             原文，最多 512 KB
  GET/POST /checkpoints、POST /checkpoints/<id>/restore   留底：不会自己清掉的版本
  GET  /where                   在桶里的哪个位置，给页面上的说明用
  POST /lend                    借一份只能读你的文件、12 小时作废的临时凭证：给装着整套 HatchOS 的外面那台机器，见 notes.py
R2 的主密钥只在本进程里，不给出去。临时凭证的做法：
https://developers.cloudflare.com/r2/api/s3/temporary-credentials/ 的「本地签名」。

平时由平台层起、死了再拉（platform-layer/vm.py 的 FileService），--follow 是跟着它退。口令和 R2 的配置读仓库根的 .env；
VPS 上它是个容器，配置从环境变量来。
"""
import base64
import hashlib
import hmac
import json
import os
import pathlib
import sys
import threading
import time
import urllib.parse
from contextlib import closing
from http.server import ThreadingHTTPServer

if __name__ == "__main__":   # 要赶在 filesapi 读口令之前
    settings = pathlib.Path(__file__).resolve().parent.parent.parent / ".env"
    for line in settings.read_text().splitlines() if settings.is_file() else ():
        key, eq, value = line.partition("=")
        if eq and (key.startswith("R2_") or key == "HOME_API_TOKEN"):
            os.environ[key] = value.strip().strip("'\"")

import objectversions
from rules import READ_MAX, refuse
from filesapi import FilesHandler
from homedisks import HomeDisk
from objectfiles import ObjectFiles, Objects, bucket_client

# 桶里的位置。一个用户一份，现在只有主人；VPS 那套要用自己的一份
HOME_PORT, HOME_ROOT = 18083, os.environ.get("HOME_ROOT") or "home/main/"   # 下面 files/ 是文件，versions/ 是历史版本
LEND_S = 12 * 3600
DISKS = {18085: "hatch-e2b-home",   # 口 → 盘名，一端一块。JuiceFS 只能把东西放在桶最上层的一个目录里
         18086: os.environ.get("HATCHOS_HOME_DISK") or "hatch-vm-home"}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def temporary_credential(prefix: str, ttl_s: int, now: float | None = None, scope: str = "object-read-write") -> dict:
    """只认 prefix 下面的对象、ttl_s 秒后作废的一份凭证。用主密钥在本地签，不联网。"""
    env, now = os.environ, int(now or time.time())
    claims = {"bucket": env["R2_BUCKET"], "scope": scope,
              "paths": {"prefixPaths": [prefix], "objectPaths": []},
              "sub": env["R2_ACCOUNT_ID"], "iss": env["R2_ACCESS_KEY_ID"],
              "aud": urllib.parse.urlparse(env["R2_ENDPOINT"]).netloc, "iat": now, "exp": now + ttl_s}
    body = ".".join(_b64(json.dumps(part, separators=(",", ":")).encode()) for part in ({"alg": "HS256", "typ": "JWT"}, claims))
    token = body + "." + _b64(hmac.new(env["R2_SECRET_ACCESS_KEY"].encode(), body.encode(), hashlib.sha256).digest())
    return {"endpoint": env["R2_ENDPOINT"], "bucket": env["R2_BUCKET"], "prefix": prefix.rstrip("/"),
            "access_key_id": env["R2_ACCESS_KEY_ID"], "secret_access_key": hashlib.sha256(token.encode()).hexdigest(),
            "session_token": base64.b64encode(f"jwt/{token}".encode()).decode(), "expires_at": now + ttl_s}


def _checkpoint(v: dict) -> dict:
    return {"id": v["id"], "target": "home", "name": v["label"], "files": v["files"],
            "size_bytes": v["size_bytes"], "skipped": v["skipped"],
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(v["created_at"]))}


def make_handler(s3, bucket: str, root: str = HOME_ROOT):
    class Handler(FilesHandler):
        files = ObjectFiles(Objects(s3, bucket, root + "files/"))
        versions = objectversions.ObjectVersions(files, Objects(s3, bucket, root + "versions/"))

        def get(self, path, query):
            if path == "/all":   # 记忆索引对账用：一次问清有哪些文件、各是哪一版
                return 200, {"files": [{"name": o["name"], "etag": o["etag"]} for o in self.files.objects.under()[0]]}
            if path == "/where":
                return 200, {"bucket": bucket, "prefix": self.files.objects.prefix}
            if path == "/read":
                with closing(self.files.open(query.get("path", ""))["Body"]) as body:
                    return self._send(body.read(READ_MAX), "text/plain; charset=utf-8")
            if path == "/checkpoints":
                return 200, {"checkpoints": [_checkpoint(v) for v in self.versions.all(kept_only=True)]}
            return super().get(path, query)

        def post(self, path, data):
            if path == "/lend":
                return 200, temporary_credential(self.files.objects.prefix, LEND_S, scope="object-read-only")
            with self.files.lock:   # 可重入
                if path == "/checkpoints":
                    return 200, _checkpoint(self.versions.capture(data.get("name") or "", keep=True))
                if path.startswith("/checkpoints/") and path.endswith("/restore"):
                    return 200, self.versions.restore(path.split("/")[2])
                return super().post(path, data)

        def _send(self, data: bytes, kind: str):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    return Handler


def make_disk_handler(s3, bucket: str, volume: str):
    class Handler(FilesHandler):
        disk = HomeDisk(Objects(s3, bucket, "home-disks/"), Objects(s3, bucket, volume + "/"), temporary_credential)

        def get(self, path, query):
            if path == "/disk":
                return 200, self.disk.look()
            raise refuse(404, "unknown route")

        def post(self, path, data):
            if path == "/claim":
                return 200, self.disk.claim(str(data.get("machine") or ""), data.get("force") is True)
            if path == "/attached":
                return 200, self.disk.attached(int(data["generation"]))
            if path == "/renew":
                return 200, self.disk.renew(str(data.get("machine") or ""))
            raise refuse(404, "unknown route")
    return Handler


def follow_parent():
    """标准输入那头是起它的平台层；那头没了就跟着退，免得留下一个用旧代码的占着口。"""
    sys.stdin.buffer.read()
    os._exit(0)


def main():
    if "--follow" in sys.argv:
        threading.Thread(target=follow_parent, daemon=True).start()
    s3, bucket, host = bucket_client(), os.environ["R2_BUCKET"], os.environ.get("FILES_HOST", "127.0.0.1")
    handlers = {HOME_PORT: make_handler(s3, bucket), **{port: make_disk_handler(s3, bucket, volume) for port, volume in DISKS.items()}}
    servers = [ThreadingHTTPServer((host, port), handler) for port, handler in handlers.items()]   # 口被占着就在这里报错
    for server in servers:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    print("[files] up", flush=True)
    threading.Event().wait()


if __name__ == "__main__":
    main()
