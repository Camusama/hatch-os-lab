#!/usr/bin/env python3
"""技能：算一段文本的 SHA-256。用法：run_skill sha256.py <文本>"""
import hashlib
import sys

text = " ".join(sys.argv[1:])
print(f"文本： {text}")
print(f"SHA-256： {hashlib.sha256(text.encode()).hexdigest()}")
