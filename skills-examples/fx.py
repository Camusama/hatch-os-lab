#!/usr/bin/env python3
"""技能：查汇率（数据来自 Frankfurter 公开接口，欧洲央行参考汇率，零依赖）。
用法：run_skill fx.py [金额] <FROM> <TO>，如 fx.py 100 USD CNY；只给两种货币则按 1 算。"""
import json
import sys
import urllib.request

parts = [p.upper() for p in sys.argv[1:]]
amount = 1.0
if parts and parts[0].replace(".", "").isdigit():
    amount = float(parts.pop(0))
frm = parts[0] if len(parts) > 0 else "USD"
to = parts[1] if len(parts) > 1 else "CNY"
url = f"https://api.frankfurter.dev/v1/latest?base={frm}&symbols={to}"
with urllib.request.urlopen(url, timeout=15) as r:
    d = json.loads(r.read())
rate = d["rates"][to]
print(f"{amount:g} {frm} = {amount * rate:.4f} {to}")
print(f"汇率 1 {frm} = {rate} {to}（{d['date']}，欧洲央行参考汇率）")
