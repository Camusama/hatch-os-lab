"""只读你的文件：装在 Sprites 那台机器里，给记忆索引用（deploy/sprites/compose.sprites.yml）。

凭证是借来的：只能读你的文件那一处，12 小时作废，由后台放到 /lent，快到期了换一份。没有、过期了就照实说读不了。
  GET /all            有哪些文件，各是哪一版
  GET /file ?path=    看一个文件
"""
import json
import os
import time
from http.server import ThreadingHTTPServer

from filesapi import FilesHandler
from objectfiles import ObjectFiles, Objects, bucket_client
from rules import refuse

LENT = os.environ.get("LENT_CREDENTIAL", "/lent/credential.json")


class Lent:
    """现在这份凭证能看到的文件。凭证换了就重新连。"""

    def __init__(self, path: str, connect=bucket_client):
        self._path, self._connect, self._now = path, connect, None

    def files(self) -> ObjectFiles:
        try:
            version = os.stat(self._path).st_mtime_ns
            if not self._now or self._now[0] != version:
                with open(self._path) as f:
                    lent = json.load(f)
                self._now = version, lent["expires_at"], ObjectFiles(Objects(self._connect(lent), lent["bucket"], lent["prefix"] + "/"))
        except FileNotFoundError:
            raise refuse(503, "no credential yet") from None
        if time.time() > self._now[1]:
            raise refuse(503, "credential expired")
        return self._now[2]


class Notes(FilesHandler):
    lent = Lent(LENT)

    def get(self, path, query):
        if path == "/all":
            return 200, {"files": [{"name": o["name"], "etag": o["etag"]} for o in self.lent.files().objects.under()[0]]}
        if path == "/file":
            return 200, self.lent.files().read(query.get("path", ""))
        raise refuse(404, "unknown route")

    def post(self, path, data):
        raise refuse(403, "read only")


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 18083), Notes).serve_forever()
