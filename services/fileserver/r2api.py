"""文件服务：直接存在 Cloudflare R2 的文件，一个文件一个对象。跑在 Mac 上的一个小进程，机器全关着也能增删改查。

  你的文件（home）        人设、记忆、备忘、说明书型技能。不挂进任何跑命令的机器
  HatchOS VM（sandbox）   workspace/ 和 skills/，机器醒着时挂成 /workspace、/skills
  E2B 的家目录            不是一个文件一个对象，这里只管盘归哪台机器用，见 homedisks.py

Sprites 的文件在它自己的盘上，不经过这里。
各听一个只在本机回环的口，都要口令。增删改查和历史版本见 filesapi.py，另有：
  GET  /read ?path=             原文，最多 512 KB
  GET/POST /checkpoints、POST /checkpoints/<id>/restore   留底：不会自己清掉的版本
  GET  /checkpoints/<id>/archive   一份留底打成的 tar.gz，复制机器时灌新机器用
  GET  /where                   在桶里的哪个位置，给页面上的说明用
  GET  /changed                 上次从这里改动是几秒前（跑命令前用它判断机器那边的目录缓存过期没有）
  POST /mount                   给机器挂载用的临时凭证 {ttl_s}：只能读写这一个目录，到点作废。你的文件没有这个口
  GET/PUT /home-backups、GET /home-backups/<id>   只有 HatchOS VM 有：它的家目录 ~ 的备份，见 homebackups.py
R2 的主密钥只在本进程里，不给出去。临时凭证的做法：
https://developers.cloudflare.com/r2/api/s3/temporary-credentials/ 的「本地签名」。

平时由平台层起、死了再拉（platform-layer/vm.py 的 FileService），--follow 是跟着它退。口令和 R2 的配置读仓库根的 .env。
"""
import base64
import hashlib
import hmac
import json
import os
import pathlib
import shutil
import sys
import threading
import time
import urllib.parse
from contextlib import closing
from dataclasses import dataclass
from http.server import ThreadingHTTPServer

if __name__ == "__main__":   # 要赶在 filesapi 读口令之前
    for line in (pathlib.Path(__file__).resolve().parents[2] / ".env").read_text().splitlines():
        key, eq, value = line.partition("=")
        if eq and (key.startswith("R2_") or key == "HOME_API_TOKEN"):
            os.environ[key] = value.strip().strip("'\"")

import objectversions
from rules import READ_MAX, refuse
from filesapi import FilesHandler
from homebackups import HomeBackups, with_home_backups
from homedisks import HomeDisk
from objectfiles import FOLDER, ObjectFiles, Objects, bucket_client

TTL_MAX = 7 * 24 * 3600


@dataclass(frozen=True)
class Area:
    port: int
    root: str                      # 桶里的位置：下面 files/ 是文件，versions/ 是历史版本。一个用户一个，现在只有主人
    tops: tuple[str, ...] = ()
    mountable: bool = True


AREAS = {"home": Area(18083, "home/main/", mountable=False),
         "sandbox": Area(18084, "hatchos-vm/main/", ("workspace", "skills"))}
DISKS = {18085: "hatch-e2b-home"}   # 口 → 盘名。JuiceFS 只能把东西放在桶最上层的一个目录里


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


def _checkpoint(v: dict, name: str) -> dict:
    return {"id": v["id"], "target": "home" if name == "home" else "sandbox", "name": v["label"], "files": v["files"],
            "size_bytes": v["size_bytes"], "skipped": v["skipped"],
            "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(v["created_at"]))}


def make_handler(s3, bucket: str, name: str):
    area = AREAS[name]

    class Handler(FilesHandler):
        files = ObjectFiles(Objects(s3, bucket, area.root + "files/"), area.tops)
        versions = objectversions.ObjectVersions(files, Objects(s3, bucket, area.root + "versions/"))

        def get(self, path, query):
            if path == "/changed":
                return 200, {"seconds_ago": time.monotonic() - self.files.changed_at}
            if path == "/all":   # 记忆索引对账用：一次问清有哪些文件、各是哪一版
                return 200, {"files": [{"name": o["name"], "etag": o["etag"]} for o in self.files.objects.under()[0]]}
            if path == "/where":
                return 200, {"bucket": bucket, "prefix": self.files.objects.prefix}
            if path == "/read":
                with closing(self.files.open(query.get("path", ""))["Body"]) as body:
                    return self._send(body.read(READ_MAX), "text/plain; charset=utf-8")
            if path == "/checkpoints":
                return 200, {"checkpoints": [_checkpoint(v, name) for v in self.versions.all(kept_only=True)]}
            if path.startswith("/checkpoints/") and path.endswith("/archive"):
                return self._send(self.versions.archive(path.split("/")[2]), "application/gzip")
            return super().get(path, query)

        def post(self, path, data):
            with self.files.lock:   # 可重入。正在整个换版本时，换完才给凭证
                if path == "/mount" and area.mountable:
                    return 200, temporary_credential(self.files.objects.prefix, max(900, min(int(data.get("ttl_s") or 0), TTL_MAX)))
                if path == "/checkpoints":
                    return 200, _checkpoint(self.versions.capture(data.get("name") or "", keep=True), name)
                if path.startswith("/checkpoints/") and path.endswith("/restore"):
                    return 200, self.versions.restore(path.split("/")[2])
                return super().post(path, data)

        def _send(self, data: bytes, kind: str):
            self.send_response(200)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send_raw(self, rel):
            self._send_object(self.files.open(rel))

        def _send_object(self, got: dict):
            with closing(got["Body"]) as body:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(got["ContentLength"]))
                self.end_headers()
                shutil.copyfileobj(body, self.wfile)
    return with_home_backups(Handler, HomeBackups(Objects(s3, bucket, area.root + "home/"))) if name == "sandbox" else Handler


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
    s3, bucket, servers = bucket_client(), os.environ["R2_BUCKET"], []
    for name, area in AREAS.items():
        handler = make_handler(s3, bucket, name)
        servers.append((ThreadingHTTPServer(("127.0.0.1", area.port), handler), handler, area))   # 口被占着就在这里报错
    disks = [ThreadingHTTPServer(("127.0.0.1", port), make_disk_handler(s3, bucket, volume)) for port, volume in DISKS.items()]
    for server in [*(server for server, *_ in servers), *disks]:
        threading.Thread(target=server.serve_forever, daemon=True).start()
    print("[files] up", flush=True)
    while True:   # 顶层文件夹要一直在：挂载时要挂它们。没连上网就等连上
        try:
            for _, handler, area in servers:
                for top in area.tops or ("",):
                    handler.files.objects.put(top and top + "/", b"", new=True, **FOLDER)
            break
        except Exception as exc:
            print(f"[files] R2 暂时连不上：{type(exc).__name__}: {exc}", flush=True)
            time.sleep(5)
    threading.Event().wait()


if __name__ == "__main__":
    main()
