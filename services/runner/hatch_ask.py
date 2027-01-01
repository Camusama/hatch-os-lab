#!/usr/bin/env -S python3 -I
"""在装着整套 HatchOS 的那台 Sprites 里替后台送一封信，把回答印出来。口令在这里现读，不出这台机器。

  hatch-ask <去哪> <最多几秒> <内容> [主人定的规矩]
    去哪     /路径 是入口 edge；:端口/路径 是这台机器上的另一间（保险柜的写入面、登录代理）
    内容     JSON；GET 就是只看；@文件 是内容放在文件里，读完删掉
    规矩     {"levels": {谁: 审批等级}, "grant": 批准过的内容的哈希或 null}。有就先写进这台机器的库，等审批那一关认了再送信

回答是一行 JSON，没送到是 {"error", "status": 502}。整台冷启动时里面要过几秒才接，先等它；信只送一次，不重送。"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

EDGE = os.environ.get("HATCH_EDGE", "http://127.0.0.1:17088")
SETTINGS = os.environ.get("HATCH_SETTINGS", "/opt/hatch-os-lab/.env")
TOKENS = {"edge": ("X-Main-Agent-Token", "MAIN_AGENT_TOKEN"), "17081": ("X-Admin-Token", "VAULT_ADMIN_TOKEN")}   # 各间认各自的口令
BOOTING_S = 120      # 开机不到这么久，里面可能还没起齐
WAIT_S = 60
AGREE_S = 15         # 审批那一关每 5 秒读一次库
PSQL = ["docker", "exec", "-i", "hatch-postgres", "psql", "-U", "hatch", "-d", "hatch", "-qAt", "-v", "ON_ERROR_STOP=1"]
# 等级照单全收，单子上没有的删掉；批准只管这一次，印出它在这台机器上的编号
OBEY = """with w as (select :'rules'::jsonb as w),
gone as (delete from approval_levels where (subject = 'default' or left(subject, 7) = 'caller:')
         and not (select w->'levels' from w) ? subject),
put as (insert into approval_levels (subject, level) select key, value from w, jsonb_each_text(w->'levels')
        on conflict (subject) do update set level = excluded.level where approval_levels.level <> excluded.level)
insert into approved_commands (cmd_sha256, action, scope, thread_id, ask_key, expires_at)
select w->>'grant', 'handed over', 'once', 'outside', gen_random_uuid()::text, now() + interval '5 minutes'
from w where w->>'grant' is not null returning id;"""


def setting(name):
    with open(SETTINGS) as f:
        return next(line.split("=", 1)[1].strip() for line in f if line.startswith(name + "="))


def ask(where, body, limit, approval=""):
    base, room = (EDGE, "edge") if where.startswith("/") else ("http://127.0.0.1", where[1:].split("/")[0])
    headers = {"Content-Type": "application/json"}
    if room in TOKENS:
        header, name = TOKENS[room]
        headers[header] = setting(name)
    if approval:
        headers["X-Approval-Id"] = approval
    try:
        with urllib.request.urlopen(urllib.request.Request(base + where, body, headers), timeout=limit) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as exc:
        said = exc.read().decode()
        try:
            said = json.loads(said)["error"]
        except (ValueError, KeyError, TypeError):
            pass   # 不是我们自己的写法，原样给
        return {"error": str(said)[:300], "status": exc.code}
    except (OSError, ValueError) as exc:
        return {"error": f"{room}: {exc}", "status": 502}


def obey(rules):
    """→ (批准的编号, 没办成的原因)。没办成就不送信：宁可不做，也不按旧规矩做。"""
    done = subprocess.run([*PSQL, "-v", "rules=" + json.dumps(rules)], input=OBEY, capture_output=True, text=True, timeout=30)
    if done.returncode:
        return "", f"主人定的规矩没写进去：{done.stderr.strip()[-200:]} (fail-closed)"
    until = time.time() + AGREE_S
    while ask("/policy", None, 5).get("levels") != rules["levels"]:
        if time.time() > until:
            return "", "审批那一关还没认最新的规矩 (fail-closed)"
        time.sleep(0.3)
    return done.stdout.strip(), ""


def wait_for_boot():
    with open("/proc/uptime") as f:
        if float(f.read().split()[0]) > BOOTING_S:
            return
    until = time.time() + WAIT_S
    while "error" in ask("/sandbox/skills", None, 5) and time.time() < until:
        time.sleep(0.3)


def main(where, limit, given, rules=""):
    if given.startswith("@"):
        letter = given[1:]
        with open(letter) as f:
            given = f.read()
        os.unlink(letter)
    if os.path.exists("/proc/uptime"):
        wait_for_boot()
    approval, refused = obey(json.loads(rules)) if rules else ("", "")
    said = {"error": refused, "status": 502} if refused else ask(where, None if given == "GET" else given.encode(), int(limit), approval)
    print(json.dumps(said, ensure_ascii=False))


if __name__ == "__main__":
    main(*sys.argv[1:])
