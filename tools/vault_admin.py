#!/usr/bin/env python3
"""模拟“用户本人在客户端直写安全盒”的命令行（仅用 Python 标准库）。

它走 authd 的写入面（宿主机回环 127.0.0.1:18081），是给人用的。
agent 侧没有、也不应该有任何代码调用它。

管理口令：环境变量 VAULT_ADMIN_TOKEN，或参数 --admin-token。
条目密码：交互输入（不回显），或从标准输入读一行；故意不提供命令行参数，
因为参数会进 shell 历史和进程列表。

用法：
  export VAULT_ADMIN_TOKEN=...
  python3 tools/vault_admin.py add --label bestbuy.com \\
      --username someone@example.com --origin https://www.bestbuy.com
  python3 tools/vault_admin.py list
  python3 tools/vault_admin.py delete <entry_id>
  python3 tools/vault_admin.py audit
"""
import argparse
import getpass
import json
import os
import sys
import urllib.error
import urllib.request

VAULT = "http://127.0.0.1:18081"
# 不走系统代理：密码只该在本机回环上走
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def call(token, path, obj=None):
    req = urllib.request.Request(
        VAULT + path, data=None if obj is None else json.dumps(obj).encode(),
        headers={"Content-Type": "application/json", "X-Admin-Token": token})
    try:
        with OPENER.open(req, timeout=10) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise SystemExit(f"被拒：HTTP {e.code} {e.read().decode(errors='replace')}")
    except OSError as e:
        raise SystemExit(f"连不上安全盒的写入面：{e}")


def read_password():
    if sys.stdin.isatty():
        return getpass.getpass("条目密码（不回显）：")
    return sys.stdin.readline().rstrip("\r\n")


def main():
    ap = argparse.ArgumentParser(description="安全盒写入面的模拟客户端")
    ap.add_argument("--admin-token", default=os.environ.get("VAULT_ADMIN_TOKEN"),
                    help="管理口令，默认读环境变量 VAULT_ADMIN_TOKEN")
    sub = ap.add_subparsers(dest="cmd", required=True)
    add = sub.add_parser("add", help="新建一条登录，密码交互输入或从标准输入读")
    add.add_argument("--label", required=True)
    add.add_argument("--username", required=True)
    add.add_argument("--origin", required=True, help="精确 origin，如 https://www.bestbuy.com")
    sub.add_parser("list", help="列出条目（只有标签和打码账号）")
    sub.add_parser("delete", help="删除一条，立即生效").add_argument("entry_id")
    sub.add_parser("audit", help="查看审计并校验哈希链")
    args = ap.parse_args()
    if not args.admin_token:
        ap.error("缺少管理口令：设置 VAULT_ADMIN_TOKEN 或传 --admin-token")

    if args.cmd == "add":
        result = call(args.admin_token, "/admin/entries",
                      {"label": args.label, "username": args.username,
                       "password": read_password(), "bound_origin": args.origin})
        print(result["entry_id"])
    elif args.cmd == "list":
        for e in call(args.admin_token, "/admin/entries")["entries"]:
            print(e["id"], e["status"], e["kind"], e["label"],
                  e["username_hint"] or "-", e["bound_origin"] or "-", sep="  ")
    elif args.cmd == "delete":
        print(json.dumps(call(args.admin_token, "/admin/entries/delete", {"entry_id": args.entry_id})))
    else:
        result = call(args.admin_token, "/admin/audit")
        for row in result["audit"]:
            print(json.dumps(row, ensure_ascii=False))
        print("哈希链：", "完整" if result["chain_ok"] else "已断裂！")
        if not result["chain_ok"]:
            sys.exit(1)


if __name__ == "__main__":
    main()
