#!/usr/bin/env python3
"""只读：经 fileserver HTTP API 递归列出家目录，每个文件附 sha256。用法：walkhome.py <port> <out>"""
import sys, json, hashlib, urllib.request, urllib.parse, os
port, out = sys.argv[1], sys.argv[2]
tok = os.environ.get("HOME_API_TOKEN", "")
envf = os.path.expanduser("~/hatch-os-lab/.env")
if not tok and os.path.exists(envf):
    for l in open(envf):
        if l.startswith("HOME_API_TOKEN="): tok = l.split("=",1)[1].strip()
def get(route, path):
    r = urllib.request.Request(f"http://127.0.0.1:{port}{route}?path={urllib.parse.quote(path)}", headers={"X-Home-Token": tok})
    return urllib.request.urlopen(r, timeout=30).read()
lines = []
def walk(p):
    for n in json.loads(get("/list", p))["entries"]:
        q = (p.rstrip("/") + "/" + n.rstrip("/")).lstrip("/")
        if n.endswith("/"):
            lines.append(f"D {q}/"); walk(q)
        else:
            d = get("/read", q); lines.append(f"F {q} {len(d)} {hashlib.sha256(d).hexdigest()[:16]}")
walk("")
open(out, "w").write("\n".join(sorted(lines)) + "\n"); print(len(lines), "entries")
