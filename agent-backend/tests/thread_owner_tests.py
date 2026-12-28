"""LangGraph 线程库按 UID 隔离的测试。对着一次性实例跑，不许对着 :2024。
同一个线程库先后用两个 AUTH_OWNER_UID 起实例（内部令牌 = 主人身份）：
  TEST_URL=http://127.0.0.1:… TEST_TOKEN=… .venv/bin/python tests/thread_owner_tests.py seed   # UID 甲，输出线程 id
  TEST_URL=… TEST_TOKEN=… .venv/bin/python tests/thread_owner_tests.py other <线程 id>          # UID 乙
  TEST_URL=… TEST_TOKEN=… .venv/bin/python tests/thread_owner_tests.py mine <线程 id>           # 换回甲
"""
import json
import os
import sys
import urllib.error
import urllib.request

URL, TOKEN = os.environ["TEST_URL"], os.environ["TEST_TOKEN"]
assert ":2024" not in URL and ":212" not in URL, "不许对着主实例跑"
bad = 0


def call(method, path, body=None):
    r = urllib.request.Request(URL + path, method=method,
                               data=None if body is None else json.dumps(body).encode(),
                               headers={"content-type": "application/json",
                                        "authorization": f"Internal {TOKEN}",
                                        "x-auth-scheme": "langsmith"})  # studio 头也不能绕过归属
    try:
        with urllib.request.urlopen(r, timeout=20) as x:
            return x.status, json.loads(x.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, None


def check(name, got, want):
    global bad
    bad += got != want
    print("PASS" if got == want else "FAIL", name, "" if got == want else f"got={got!r} want={want!r}")


mode, tid = sys.argv[1], (sys.argv[2:] or [None])[0]
if mode == "seed":
    # 冒名写别人的 owner_uid 也会被改回请求者自己的
    code, t = call("POST", "/threads", {"metadata": {"owner_uid": "someone-else"}})
    assert code == 200 and t["metadata"]["owner_uid"] != "someone-else", (code, t)
    print(t["thread_id"])
elif mode == "other":
    check("搜不到", call("POST", "/threads/search", {"limit": 50}), (200, []))
    for m, p, b in [("GET", "", None), ("GET", "/state", None), ("POST", "/history", {}),
                    ("PATCH", "", {"metadata": {"x": 1}}), ("GET", "/runs", None),
                    ("POST", "/state", {"values": {"messages": []}}),
                    ("POST", "/runs", {"assistant_id": "agent", "input": {"messages": []}}),
                    ("DELETE", "", None)]:
        code, out = call(m, f"/threads/{tid}{p}", b)
        check(f"{m} {p or '/'} 够不着", code in (403, 404) or out == [], True)
    check("store 不开放", call("POST", "/store/items/search", {"namespace_prefix": []})[0], 403)
else:
    check("主人搜得到", [t["thread_id"] for t in call("POST", "/threads/search", {"limit": 50})[1]], [tid])
    check("主人读得到，没被改过", "x" in call("GET", f"/threads/{tid}")[1]["metadata"], False)
    check("主人读状态", call("GET", f"/threads/{tid}/state")[0], 200)
    check("主人改", call("PATCH", f"/threads/{tid}", {"metadata": {"y": 1}})[0], 200)
    check("主人删", call("DELETE", f"/threads/{tid}")[0] in (200, 204), True)
print("失败", bad, file=sys.stderr)
sys.exit(bool(bad))
