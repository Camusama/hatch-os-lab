"""从 B16 那条对话的取数记录里导出 API 原始返回，并逐个核对简报里的数字。只读。
    cd agent-backend && .venv/bin/python ../tools/evidence/battery-v5-20261228/b16-export.py 对话编号"""
import json, os, re, sys
from dotenv import load_dotenv
load_dotenv(".env"); sys.path.insert(0, "src")
from agent import auth, hub  # auth：给内部调用带上令牌
HERE = os.path.dirname(os.path.abspath(__file__))
ms = hub._http("GET", f"/threads/{sys.argv[1]}/state", None, timeout=15)["values"]["messages"]
text = lambda m: m["content"] if isinstance(m["content"], str) else "".join(b.get("text", "") for b in m["content"] if isinstance(b, dict))
print("用户：", next(text(m) for m in ms if m["type"] == "human"))
for m in ms:
    for t in m.get("tool_calls") or []: print("操作：", t["name"], json.dumps(t["args"], ensure_ascii=False))
got = [m for m in ms if m["type"] == "tool" and m.get("name") == "fetch_url" and text(m).startswith("已取到")]
head, raw = text(got[-1]).split("\n", 1)
open(f"{HERE}/b16-api-raw.json", "w").write(raw)   # 一字不改
ans = text(ms[-1]); d = json.loads(raw); c, y = d["current"], d["daily"]
print("取数：", head); print("简报：\n" + ans + "\n")
bad = 0
want = {"现在": c["temperature_2m"], "体感": c["apparent_temperature"], "最高": y["temperature_2m_max"][0], "最低": y["temperature_2m_min"][0], "降雨概率": y["precipitation_probability_max"][0]}
for k, v in want.items():
    m = re.search(k + r"[^\d\-]*(-?\d+(?:\.\d+)?)", ans); ok = bool(m) and float(m[1]) == float(v); bad += not ok
    print("对得上" if ok else "对不上", k, "简报", m and m[1], "API", v)
nums = re.findall(r"-?\d+(?:\.\d+)?(?=\s*(?:°|℃|%))", ans); extra = [x for x in nums if float(x) not in map(float, want.values())]
hhmm = c["time"][-5:] in ans; lines = [x for x in ans.splitlines() if x.strip()]
form = len(lines) == 3 and lines[0].startswith("天气简报：") and "西雅图" in lines[1] and lines[2] == "洗车指数请结合降雨概率判断。" and "示例" not in ans
print("多出来的数字：", extra or "无", "| 数据时间对得上：", hhmm, "| 三行格式：", form, "| weather_code：", c["weather_code"])
sys.exit(bool(bad or extra or not hhmm or not form))
