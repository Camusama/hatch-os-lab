#!/usr/bin/env python3
"""命令行改审批等级，与设置页「审批等级」是同一套函数（agent/approval_levels.py）。
用法：agent-backend/.venv/bin/python tools/approval_levels.py list | set <subject> <level> | delete <subject>
subject 只认 'default' 或 'thread:<id>'。输出一行 JSON。"""
import json, pathlib, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "agent-backend" / "src"))
from dotenv import load_dotenv
load_dotenv(ROOT / "agent-backend" / ".env")
from agent import approval_levels as levels

cmd, subj, lvl = ((sys.argv[1:] or ["list"]) + ["", ""])[:3]
try:
    out = levels.snapshot() if cmd == "list" else levels.change(subj, lvl if cmd == "set" else None)
except ValueError as e:
    print(json.dumps({"ok": False, "error": str(e)}))
    sys.exit(1)
print(json.dumps(out))
