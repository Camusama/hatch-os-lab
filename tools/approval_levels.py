#!/usr/bin/env python3
"""命令行改审批等级，与设置页「审批等级」是同一套函数（agent/policy/approval_levels.py）。

用法：agent-backend/.venv/bin/python tools/approval_levels.py list | set <subject> <level> | delete <subject>
subject 只认 'default' 或 'thread:<id>'。输出一行 JSON。
"""
import json
import sys

import use_backend  # noqa: F401  让下一行找得到 agent
from agent.policy import approval_levels as levels


def main() -> int:
    command, subject, level = ((sys.argv[1:] or ["list"]) + ["", ""])[:3]
    try:
        if command == "list":
            result = levels.snapshot()
        else:   # delete 就是把等级改回「跟随默认」（None）
            result = levels.change(subject, level if command == "set" else None)
    except ValueError as e:
        print(json.dumps({"ok": False, "error": str(e)}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
