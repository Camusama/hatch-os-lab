"""事实本体：家目录里的 Markdown，经文件服务的接口读。这里只读，从不写。"""
import json
import urllib.error
import urllib.parse
import urllib.request

NOT_MEMORY = ("skills/",)   # 说明书是做法，不是记忆，有单独的清单


def is_memory(name):
    return name.endswith(".md") and not name.startswith(NOT_MEMORY) and not any(p.startswith(".") for p in name.split("/"))


class Home:
    def __init__(self, url, token):
        self._url, self._token = url.rstrip("/"), token

    def _get(self, path):
        req = urllib.request.Request(self._url + path, headers={"X-Home-Token": self._token})
        with urllib.request.urlopen(req, timeout=8) as r:
            return json.loads(r.read())

    def versions(self):
        """{文件: 版本}，一次问完。"""
        return {f["name"]: f["etag"] for f in self._get("/all")["files"] if is_memory(f["name"])}

    def read(self, name):
        """全文；刚被删了返回 None。"""
        try:
            got = self._get(f"/file?path={urllib.parse.quote(name)}")
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
        return "" if got["binary"] else got["content"]
