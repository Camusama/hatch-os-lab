#!/usr/bin/env python3
"""技能：抓取一个网页的正文摘要（零依赖，html.parser 去标签）。
用法：run_skill fetch.py <URL>"""
import re
import sys
import urllib.request
from html.parser import HTMLParser


class Text(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.title = ""
        self._skip = 0
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript"):
            self._skip += 1
        if tag == "title":
            self._in_title = True

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript") and self._skip:
            self._skip -= 1
        if tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data
        else:
            self.parts.append(data)


url = sys.argv[1] if len(sys.argv) > 1 else ""
if not url.startswith(("http://", "https://")):
    print("用法：fetch.py <http(s)://...>")
    raise SystemExit(1)
req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (hatch-sandbox fetch skill)"})
with urllib.request.urlopen(req, timeout=20) as r:
    raw = r.read().decode("utf-8", errors="replace")
p = Text()
p.feed(raw)
text = re.sub(r"\s+", " ", " ".join(p.parts)).strip()
print(f"标题： {p.title.strip() or '(无)'}")
print(f"正文共 {len(text)} 字，前 1200 字：")
print(text[:1200])
