#!/usr/bin/env -S python3 -I
"""在装着整套 HatchOS 的那台 Sprites 里替后台送一封信给入口 edge，把回答印出来。口令在这里现读，不出这台机器。

  hatch-ask <入口路径> <最多几秒> <内容>     内容是 JSON；GET 就是只看；@文件 是内容放在文件里，读完删掉

回答是一行 JSON，没送到是 {"error", "status": 502}。整台冷启动时里面要过几秒才接，先等它；信只送一次，不重送。"""
import json
import os
import sys
import time
import urllib.error
import urllib.request

EDGE = os.environ.get("HATCH_EDGE", "http://127.0.0.1:17088")
SETTINGS = os.environ.get("HATCH_SETTINGS", "/opt/hatch-os-lab/.env")
BOOTING_S = 120      # 开机不到这么久，里面可能还没起齐
WAIT_S = 60


def token():
    with open(SETTINGS) as f:
        return next(line.split("=", 1)[1].strip() for line in f if line.startswith("MAIN_AGENT_TOKEN="))


def ask(path, body, limit):
    request = urllib.request.Request(EDGE + path, body, {"X-Main-Agent-Token": token(), "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=limit) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        said = exc.read().decode()
        try:
            said = json.loads(said)["error"]
        except (ValueError, KeyError, TypeError):
            pass   # 不是我们自己的写法，原样给
        return {"error": str(said)[:300], "status": exc.code}
    except (OSError, ValueError) as exc:
        return {"error": f"edge: {exc}", "status": 502}


def wait_for_boot():
    with open("/proc/uptime") as f:
        if float(f.read().split()[0]) > BOOTING_S:
            return
    until = time.time() + WAIT_S
    while "error" in ask("/sandbox/skills", None, 5) and time.time() < until:
        time.sleep(0.3)


def main(path, limit, given):
    if given.startswith("@"):
        letter = given[1:]
        with open(letter) as f:
            given = f.read()
        os.unlink(letter)
    if os.path.exists("/proc/uptime"):
        wait_for_boot()
    print(json.dumps(ask(path, None if given == "GET" else given.encode(), int(limit)), ensure_ascii=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
