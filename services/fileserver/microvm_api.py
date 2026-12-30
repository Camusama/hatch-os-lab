"""Sandbox（微型虚拟机）的用户目录：存在 R2，机器不开也能增删改查；机器开着时挂成 /workspace 的就是它。

增删改查和历史版本见 filesapi.py，另有：
  GET  /changed                 上次从这里改动是几秒前（跑命令前用它判断机器那边的目录缓存过期没有）
  POST /mount                   给机器挂载用的临时凭证 {ttl_s}：只能读写这个目录，到点作废
  GET/POST /checkpoints、POST /checkpoints/<id>/restore   留底：不会自己清掉的版本
R2 的主密钥只在本进程里，不给出去。临时凭证的做法：
https://developers.cloudflare.com/r2/api/s3/temporary-credentials/ 的「本地签名」。
"""
import base64
import hashlib
import hmac
import json
import os
import shutil
import time
import urllib.parse
from contextlib import closing
from http.server import ThreadingHTTPServer

from filesapi import FilesHandler
from objectfiles import FOLDER, ObjectFiles, Objects, bucket_client
from objectversions import ObjectVersions

USER = "main"                     # 一个用户一个目录；现在只有主人
ROOT = f"sandbox-users/{USER}/"   # 和活盘卷 vol/、快照 snapshots/ 分开
FILES, VERSIONS = ROOT + "files/", ROOT + "versions/"
TTL_MAX = 24 * 3600


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def temporary_credential(prefix: str, ttl_s: int, now: float | None = None) -> dict:
    """只认 prefix 下面的对象、ttl_s 秒后作废的一份凭证。用主密钥在本地签，不联网。"""
    env, now = os.environ, int(now or time.time())
    claims = {"bucket": env["R2_BUCKET"], "scope": "object-read-write",
              "paths": {"prefixPaths": [prefix], "objectPaths": []},
              "sub": env["R2_ACCOUNT_ID"], "iss": env["R2_ACCESS_KEY_ID"],
              "aud": urllib.parse.urlparse(env["R2_ENDPOINT"]).netloc, "iat": now, "exp": now + ttl_s}
    body = ".".join(_b64(json.dumps(part, separators=(",", ":")).encode()) for part in ({"alg": "HS256", "typ": "JWT"}, claims))
    token = body + "." + _b64(hmac.new(env["R2_SECRET_ACCESS_KEY"].encode(), body.encode(), hashlib.sha256).digest())
    return {"endpoint": env["R2_ENDPOINT"], "bucket": env["R2_BUCKET"], "prefix": prefix.rstrip("/"),
            "access_key_id": env["R2_ACCESS_KEY_ID"], "secret_access_key": hashlib.sha256(token.encode()).hexdigest(),
            "session_token": base64.b64encode(f"jwt/{token}".encode()).decode(), "expires_at": now + ttl_s}


def _checkpoint(v: dict) -> dict:
    return {"id": v["id"], "target": "sandbox", "name": v["label"], "files": v["files"], "size_bytes": v["size_bytes"],
            "skipped": v["skipped"], "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(v["created_at"]))}


def make_handler(s3, bucket: str):
    class Handler(FilesHandler):
        files = ObjectFiles(Objects(s3, bucket, FILES))
        versions = ObjectVersions(files, Objects(s3, bucket, VERSIONS))

        def get(self, path, query):
            if path == "/changed":
                return 200, {"seconds_ago": time.monotonic() - self.files.changed_at}
            if path == "/checkpoints":
                return 200, {"checkpoints": [_checkpoint(v) for v in self.versions.all(kept_only=True)]}
            return super().get(path, query)

        def post(self, path, data):
            if path == "/mount":
                with self.files.lock:   # 正在整个换版本时，换完才给
                    return 200, temporary_credential(FILES, max(900, min(int(data.get("ttl_s") or 0), TTL_MAX)))
            if path == "/checkpoints":
                with self.files.lock:
                    return 200, _checkpoint(self.versions.capture(data.get("name") or "", keep=True))
            if path.startswith("/checkpoints/") and path.endswith("/restore"):
                with self.files.lock:
                    return 200, self.versions.restore(path.split("/")[2])
            return super().post(path, data)

        def _send_raw(self, rel):
            got = self.files.open(rel)
            with closing(got["Body"]) as body:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(got["ContentLength"]))
                self.end_headers()
                shutil.copyfileobj(body, self.wfile)
    return Handler


if __name__ == "__main__":
    host, _, port = os.environ.get("MICROVM_API_LISTEN", "127.0.0.1:18085").rpartition(":")
    handler = make_handler(bucket_client(), os.environ["R2_BUCKET"])
    handler.files.objects.put("", b"", new=True, **FOLDER)
    print("[microvm_api] up", flush=True)
    ThreadingHTTPServer((host, int(port)), handler).serve_forever()
