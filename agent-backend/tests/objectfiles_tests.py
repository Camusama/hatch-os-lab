#!/usr/bin/env python3
"""R2 用户目录的离线测试：增删改查、版本、退回、临时凭证。R2 换成内存里的假桶，规矩照实测过的来：
    cd agent-backend && env -i HOME=$HOME PATH=/usr/bin:/bin .venv/bin/python tests/objectfiles_tests.py
"""
import base64
import datetime
import hashlib
import io
import json
import os
import pathlib
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import jwt

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / "services/fileserver"))
os.environ.update(HOME_API_TOKEN="t", R2_ACCOUNT_ID="acct", R2_ENDPOINT="https://acct.r2.example", R2_BUCKET="b",
                  R2_ACCESS_KEY_ID="main-id", R2_SECRET_ACCESS_KEY="main-secret-main-secret-main-secret")
import r2api  # noqa: E402
import objectversions  # noqa: E402
from rules import Refused  # noqa: E402

BAD = 0


def check(name, got, want=True):
    global BAD
    BAD += got != want
    print(("PASS  " if got == want else f"FAIL  {got!r} != {want!r}  ") + name, flush=True)


class Nope(Exception):
    def __init__(self, status):
        self.response = {"ResponseMetadata": {"HTTPStatusCode": status}}


class Body:
    """和 boto3 给的一样：能 read、能 close，别的都没有。"""

    def __init__(self, data):
        self.read, self.close = io.BytesIO(data).read, lambda: None


class FakeR2:
    """只有用到的几个动作。列目录一页最多 3 条，翻页的毛病才露得出来。"""

    def __init__(self):
        self.all, self.calls = {}, 0

    def _meta(self, data):
        return {"ETag": f'"{hashlib.md5(data).hexdigest()}"', "ContentLength": len(data),
                "LastModified": datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)}

    def head_object(self, Bucket, Key):
        if Key not in self.all:
            raise Nope(404)
        return self._meta(self.all[Key])

    def get_object(self, Bucket, Key):
        return {**self.head_object(Bucket, Key), "Body": Body(self.all[Key])}

    def put_object(self, Bucket, Key, Body, IfMatch=None, IfNoneMatch=None, **_):
        if IfNoneMatch and Key in self.all or IfMatch and (Key not in self.all or self._meta(self.all[Key])["ETag"] != IfMatch):
            raise Nope(412)
        self.all[Key] = Body

    def copy_object(self, Bucket, Key, CopySource, CopySourceIfMatch):
        if self.head_object(Bucket, CopySource["Key"])["ETag"] != CopySourceIfMatch:
            raise Nope(412)
        self.all[Key] = self.all[CopySource["Key"]]

    def delete_objects(self, Bucket, Delete):
        for o in Delete["Objects"]:
            self.all.pop(o["Key"], None)
        return {}

    def list_objects_v2(self, Bucket, Prefix, Delimiter=None, MaxKeys=3, ContinuationToken=""):
        rows = {}
        for k in sorted(k for k in self.all if k.startswith(Prefix)):
            rest = k[len(Prefix):]
            folder = Prefix + rest.split("/")[0] + "/" if Delimiter and "/" in rest else None
            rows[folder or k] = folder is None
        names = [n for n in rows if n > ContinuationToken][:MaxKeys + 1]
        page, more = names[:MaxKeys], len(names) > MaxKeys
        return {"Contents": [{"Key": k, "Size": len(self.all[k]), **self._meta(self.all[k])} for k in page if rows[k]],
                "CommonPrefixes": [{"Prefix": k} for k in page if not rows[k]], "IsTruncated": more,
                "NextContinuationToken": page[-1] if page else ""}


r2 = FakeR2()
Handler = r2api.make_handler(r2, "b", "sandbox-users/main/")
files, versions = Handler.files, Handler.versions
ROOT = "sandbox-users/main/files/"
r2.all["vol/home-prod/secret"] = b"home"
r2.all["sandbox-users/main/files2/x"] = b"other"


def no(fn, *a, **k):
    try:
        fn(*a, **k)
        return "没有拒绝"
    except Refused as e:
        return e.code, e.obj["error"]


# ---- 增删改查
first = files.write("notes/a.txt", "一", must_be_new=True)
check("写进去的对象就是普通文件，上级文件夹有标记", (r2.all[ROOT + "notes/a.txt"].decode(), ROOT + "notes/" in r2.all), ("一", True))
check("读回来带的版本和写时说的一样", files.read("notes/a.txt")["sha256"], first["sha256"])
check("已经有的不当新文件写", no(files.write, "notes/a.txt", "二", must_be_new=True), (409, "already exists"))
check("看过的那一版对得上才改", files.write("notes/a.txt", "二", expected_sha256=first["sha256"])["path"], "notes/a.txt")
check("对不上不动", no(files.write, "notes/a.txt", "三", expected_sha256=first["sha256"])[0], 409)
check("内容没有被盖掉", files.read("notes/a.txt")["content"], "二")
now = files.read("notes/a.txt")["sha256"]
real_seen = files._seen


def changed_meanwhile(name, expected):
    etag = real_seen(name, expected)
    r2.all[ROOT + name] = "沙箱里刚改的".encode()
    return etag


files._seen = changed_meanwhile
check("比过之后、写之前沙箱改了：R2 那一步也拦得住", no(files.write, "notes/a.txt", "页面改的", expected_sha256=now), (409, "changed since you read it"))
files._seen = real_seen
check("沙箱改的还在", files.read("notes/a.txt")["content"], "沙箱里刚改的")
for n in range(7):
    files.write(f"many/{n}.txt", str(n))
r2.all[ROOT + "notes/link.rclonelink"] = b"a.txt"
check("翻页列得全", files.list_dir("many")["entries"], [f"{n}.txt" for n in range(7)])
check("根目录、软链接", (files.list_dir("")["entries"], [i["type"] for i in files.list_dir("notes")["items"]]), (["many/", "notes/"], ["file", "link"]))
check("没有的文件夹", no(files.list_dir, "nope"), (404, "not a directory"))
check("跑不出这个目录", [no(files.read, p)[0] for p in ("../versions/x", "a/../../x", "a\x00b")], [400, 400, 400])
check("名字前缀相同的隔壁目录列不到", [e for e in files.list_dir("")["entries"] if "x" in e], [])
check("根和 .git 不给改", [no(files.delete, p, recursive=True) for p in ("", ".", "g/.git/config")], [(400, "path not allowed")] * 3)
files.make_dir("empty/deep")
check("空文件夹留得住，重名不建", (files.list_dir("empty")["entries"], no(files.make_dir, "empty")), (["deep/"], (409, "already exists")))
check("文件下面不能再放东西", no(files.write, "notes/a.txt/b", "x"), (409, "a parent is not a directory"))
files.move("many", "moved/here")
check("整个文件夹改名", (files.list_dir("moved/here")["entries"][:2], no(files.list_dir, "many")[0]), (["0.txt", "1.txt"], 404))
check("改名不盖掉别的，也不能挪进自己", (no(files.move, "notes", "moved"), no(files.move, "moved", "moved/x")),
      ((409, "already exists"), (400, "cannot move a folder into itself")))
check("有东西的文件夹要说明才删", no(files.delete, "moved"), (409, "directory is not empty"))
r2.all[ROOT + "bin"] = b"\xff\x00"
check("不是文本的不给内容", (files.read("bin")["binary"], files.read("bin")["content"]), (True, ""))

# ---- 历史版本
one = versions.capture("第一版")
check("没变过不另记", (versions.capture("又来")["id"], versions.capture("又来")["unchanged"]), (one["id"], True))
before = {k: v for k, v in r2.all.items() if k.startswith(ROOT)}
files.delete("moved", recursive=True)
files.write("notes/a.txt", "改乱了")
files.write("extra.txt", "多出来的")
diff = versions.compare(one["id"])
check("退回会改动什么", (diff["changed"], len(diff["back"]), diff["gone"]), (["notes/a.txt"], 7, ["extra.txt"]))
back = versions.restore(one["id"])
check("退回后和那一版一模一样", {k: v for k, v in r2.all.items() if k.startswith(ROOT)}, before)
versions.restore(back["before"])
check("退错了还能退回来", (files.read("extra.txt")["content"], no(files.list_dir, "moved")[0]), ("多出来的", 404))
r2.all[ROOT + "node_modules/x/y.js"] = b"1"
check("缓存类的文件夹不记", versions.capture("带缓存")["skipped"], ["node_modules"])
versions.restore(one["id"])
check("也不会被退回动到", ROOT + "node_modules/x/y.js" in r2.all)
kept = versions.capture("动手前", keep=True)
objectversions.KEEP = 10
for n in range(12):
    files.write("roll.txt", str(n))
    versions.capture(str(n))
check("自动记的只留一批，留底的不清", (len(versions.all()) <= 11, [v["id"] for v in versions.all(kept_only=True)]), (True, [kept["id"]]))
versions.restore(kept["id"])
check("清过之后留底还退得回去", files.read("notes/a.txt")["content"], "沙箱里刚改的")
used = {e.strip('"') for i in versions._ids() for e in versions._load(i)["tree"].values() if e}
check("没有版本用到的内容清掉了、用到的都在", {k.rsplit("/", 1)[1] for k in r2.all if "/versions/blobs/" in k} >= used)
check("别处的对象一个没动", (r2.all["vol/home-prod/secret"], r2.all["sandbox-users/main/files2/x"]), (b"home", b"other"))
check("版本编号乱写没有用", no(versions.compare, "../../vol/home-prod/secret")[0], 404)

# ---- 经接口；临时凭证只认一个目录，到点作废，主密钥不在里面
server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()


def call(path, body=None, token="t"):
    req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", headers={"X-Home-Token": token},
                                 data=None if body is None else json.dumps(body).encode())
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code


given = r2api.temporary_credential("hatch-vm-home/", 3600)
signed = base64.b64decode(given["session_token"]).decode().removeprefix("jwt/")
claims = jwt.decode(signed, os.environ["R2_SECRET_ACCESS_KEY"], algorithms=["HS256"], audience="acct.r2.example")
check("凭证只开这个目录", (claims["paths"], claims["bucket"], claims["scope"]),
      ({"prefixPaths": ["hatch-vm-home/"], "objectPaths": []}, "b", "object-read-write"))
check("到点作废", claims["exp"] - claims["iat"], 3600)
check("主密钥不给出去", os.environ["R2_SECRET_ACCESS_KEY"] in json.dumps(given), False)
check("临时密钥是这么算的", given["secret_access_key"], hashlib.sha256(signed.encode()).hexdigest())
lent = call("/lend", {})
lent_claims = jwt.decode(base64.b64decode(lent["session_token"]).decode().removeprefix("jwt/"), os.environ["R2_SECRET_ACCESS_KEY"],
                         algorithms=["HS256"], audience="acct.r2.example")
check("借出去的只能读，只开你的文件那一处，12 小时作废", (lent_claims["scope"], lent_claims["paths"]["prefixPaths"], lent_claims["exp"] - lent_claims["iat"]),
      ("object-read-only", [ROOT], 12 * 3600))
check("没有口令借不到", call("/lend", {}, token=""), 403)

# ---- 外面那台机器里的只读一份
import notes  # noqa: E402
with tempfile.TemporaryDirectory() as folder:
    at, connected = os.path.join(folder, "credential.json"), []
    borrowed = notes.Lent(at, connect=lambda key: connected.append(key) or r2)
    notes.Notes.lent = borrowed
    desk = object.__new__(notes.Notes)
    check("还没送来：照实说", no(desk.get, "/all", {}), (503, "no credential yet"))
    pathlib.Path(at).write_text(json.dumps(lent))
    names = [f["name"] for f in desk.get("/all", {})[1]["files"]]
    check("列出来的和文件服务说的一样", names, [f["name"] for f in call("/all")["files"]])
    check("读得到", desk.get("/file", {"path": "notes/a.txt"})[1]["content"], files.read("notes/a.txt")["content"])
    check("凭证没换就不重连", len(connected), 1)
    check("别的一概没有，写更不行", (no(desk.get, "/versions", {}), no(desk.post, "/write", {"path": "a", "content": "x"})), ((404, "unknown route"), (403, "read only")))
    pathlib.Path(at).write_text(json.dumps({**lent, "expires_at": 1}))
    os.utime(at, (1, 1))
    check("过期了：照实说", no(desk.get, "/all", {}), (503, "credential expired"))
check("没有口令什么都不给", (call("/list?path=", token="x"), call("/write", {"path": "a", "content": ""}, token="")), (403, 403))
check("你的文件不给挂载凭证", call("/mount", {"ttl_s": 3600}), 404)
check("经接口留底、列留底", call("/checkpoints", {"name": "手动"})["id"] in [c["id"] for c in call("/checkpoints")["checkpoints"]])
check("说得出在桶里哪", call("/where"), {"bucket": "b", "prefix": ROOT})
check("两端的盘各开各的口，不是同一块", len(set(r2api.DISKS.values())), 2)

# ---- 文件页面的接口：真的文件服务，前面换成后端那层
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "src"))
from starlette.applications import Starlette  # noqa: E402
from starlette.testclient import TestClient  # noqa: E402

from agent.api import files_api  # noqa: E402

os.environ["HOME_API_URL"] = f"http://127.0.0.1:{server.server_port}"
page = TestClient(Starlette(routes=files_api.ROUTES))
AT = "/hub/files/home/"


def post(what, **body):
    return page.post(AT + what, json=body).status_code


check("页面新建；同名的不盖", (post("write", path="p.txt", content="一", new=True), post("write", path="p.txt", content="二", new=True)), (200, 409))
check("改旧文件不说看到哪一版，不给改", post("write", path="p.txt", content="二"), 400)
seen = page.get(AT + "file", params={"path": "p.txt"}).json()["sha256"]
r2.all[ROOT + "p.txt"] = "别处改的".encode()
check("看过之后被改过，不覆盖", (post("write", path="p.txt", content="二", expected=seen), r2.all[ROOT + "p.txt"].decode()), (409, "别处改的"))
r2.all[ROOT + "p.txt"] = "又改过".encode()
check("删掉", (post("delete", path="p.txt"), ROOT + "p.txt" in r2.all), (200, False))
newest = page.get(AT + "versions").json()["versions"][0]
check("删之前记了一版，找得回来", (newest["label"], post(f"versions/{newest['id']}/restore"), r2.all[ROOT + "p.txt"].decode()), ("在页面上删 p.txt 之前", 200, "又改过"))
r2.all[ROOT + "网页.html"] = b"<script>1</script>"
got = page.get(AT + "raw", params={"path": "网页.html"})
check("下载只当附件存，不在本站打开", (got.text, got.headers["content-disposition"].split(";")[0], got.headers["content-type"]), ("<script>1</script>", "attachment", "application/octet-stream"))
check("没有的地方、没有的文件", (page.get("/hub/files/nope/list").status_code, page.get(AT + "file", params={"path": "none"}).status_code), (404, 404))
print("失败", BAD, flush=True)
os._exit(bool(BAD))
