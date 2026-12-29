"""让 tools/ 里的脚本能用编排层的模块：先 import 本文件，再 from agent import …。

把 agent-backend/src 放上搜索路径，并读入 agent-backend/.env（环境里已有的不覆盖）。
脚本要用 agent-backend 的 venv 跑：agent-backend/.venv/bin/python tools/<脚本>.py
"""
import pathlib
import sys

from dotenv import load_dotenv

ROOT = pathlib.Path(__file__).resolve().parents[1]
BACKEND = ROOT / "agent-backend"
sys.path.insert(0, str(BACKEND / "src"))
load_dotenv(BACKEND / ".env")
