#!/usr/bin/env python3
"""技能：查天气（数据来自 wttr.in 的实时 JSON 接口，零依赖）。
用法：run_skill weather.py [城市]（默认 Bellevue）"""
import json
import sys
import urllib.parse
import urllib.request

city = " ".join(sys.argv[1:]) or "Bellevue"
url = f"https://wttr.in/{urllib.parse.quote(city)}?format=j1"
req = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
with urllib.request.urlopen(req, timeout=15) as r:
    d = json.loads(r.read())
cur = d["current_condition"][0]
today = d["weather"][0]
print(f"{city} 现在： {cur['temp_C']}°C（体感 {cur['FeelsLikeC']}°C），{cur['weatherDesc'][0]['value']}")
print(f"湿度 {cur['humidity']}%，风 {cur['windspeedKmph']} km/h（{cur['winddir16Point']}）")
print(f"今日： {today['mintempC']}–{today['maxtempC']}°C，日出 {today['astronomy'][0]['sunrise']}，日落 {today['astronomy'][0]['sunset']}")
