#!/usr/bin/env python3
"""记忆索引：在用户的 Markdown 里按意思找，答出自哪个文件第几行。

Muse 的做法：Markdown 是事实本体，VM 里的 Postgres 只是索引；文件切块、带行号存入，向量（机上小模型）加关键词
混合检索。这里照做：文件在 R2（经家目录接口读），索引在本机 Postgres，整个删掉也能从文件重建。
没做的如实写：没有再加一道重排模型。

只接在可信区的网里：跑命令的执行间够不着它，也够不着 Postgres。对外只经 edge，要主 agent 口令。
"""
import os
import threading
from http.server import ThreadingHTTPServer

from httpjson import JsonHandler
from index import Index
from model import Model
from source import Home

MAX_RESULTS, MAX_QUERY = 10, 500
index = None


class Handler(JsonHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_json(200 if index else 503, {"service": "memory", "ok": bool(index)})
        elif self.path == "/stats":
            self._answer(lambda: index.stats())
        else:
            self.send_json(404, {"error": "not found"})

    def do_POST(self):
        data = self.read_json()
        if self.path != "/search":
            self.send_json(404, {"error": "not found"})
            return
        query = str(data.get("query", "")).strip()[:MAX_QUERY]
        if not query:
            self.send_json(400, {"error": "query is empty"})
            return
        limit = max(1, min(int(data.get("limit", 5)), MAX_RESULTS))
        self._answer(lambda: {"results": index.search(query, limit, data.get("among", "memory"))})

    def _answer(self, ask):
        if index is None:
            self.send_json(503, {"error": "索引还在准备"})
            return
        try:
            self.send_json(200, ask())
        except Exception as exc:   # 文件服务或 Postgres 连不上：照实说，由调用方决定怎么办
            print(f"[memory] {type(exc).__name__}: {exc}", flush=True)
            self.send_json(502, {"error": f"索引这会儿用不了：{str(exc)[:200]}"})


def prepare():
    global index
    ready = Index(os.environ["MEMORY_PG_DSN"], Home(os.environ["HOME_API_URL"], os.environ["HOME_API_TOKEN"]), Model("/model"))
    index = ready
    try:
        print(f"[memory] 开机对了一遍：{ready.sync()}", flush=True)
    except Exception as exc:   # 开机时文件服务可能还没起来；每次查之前都会再对
        print(f"[memory] 开机没对成，查的时候再对：{exc}", flush=True)


if __name__ == "__main__":
    threading.Thread(target=prepare, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8010), Handler).serve_forever()
