#!/usr/bin/env python3
"""HatchOS VM 家目录 ~ 的备份：平时每天自动存一份到 R2，这里手动存、看、恢复（用 agent-backend 的 venv 跑）。

用法：
  home_backup.py list            有哪些，新的在前
  home_backup.py now             现在就存一份
  home_backup.py restore <编号>  把 ~ 换成那一份。会先让沙箱睡下，并把现在的样子存一份，换错了能再换回来
"""
import os
import sys
import time

from use_backend import BACKEND

os.chdir(BACKEND)
from agent.compute import home_backup
from integrations.hatchos import vm_home
from integrations.r2 import files_client  # noqa: E402


def main(argv):
    if argv == ["list"]:
        for b in files_client.sandbox.home_backups():
            print(b["id"], time.strftime("%Y-%m-%d %H:%M", time.localtime(b["created_at"])), f"{b['size_bytes']} 字节")
    elif argv == ["now"]:
        saved = vm_home.back_up()
        print(f"存好了：{saved['id']}，{saved['size_bytes']} 字节" if saved else "和最近那份一样，没有另存")
    elif len(argv) == 2 and argv[0] == "restore":
        home_backup.restore(argv[1])
        print("恢复好了。沙箱现在睡着，有命令时会自己醒")
    else:
        sys.exit(__doc__)


main(sys.argv[1:])
