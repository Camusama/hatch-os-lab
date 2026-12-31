"""索引本身：和文件对账、存进 Postgres、混合检索。"""
import math
import threading
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import psycopg

from chunks import split, tokens

SCHEMA = """
create schema if not exists memory_index;
create table if not exists memory_index.files (path text primary key, version text not null);
create table if not exists memory_index.chunks (
  id bigint generated always as identity primary key,
  path text not null references memory_index.files on delete cascade,
  first_line int not null, last_line int not null, body text not null,
  words text[] not null, vector bytea not null);
create index if not exists chunks_path on memory_index.chunks (path);
"""
TASKS = "agents/"   # 派出去的任务留下的回报都在这下面；别的是用户自己的记忆和笔记
WORDS_WEIGHT = 0.05   # 关键词最多加这么多分。意思相近的程度大多挤在 0.82 到 0.90 之间，这个分量刚好能改变名次
READERS = 8      # 同时读几个文件：每个都是一趟网络往返


def word_share(wanted, rows):
    """rows [(id, 词集)] → {id: 0 到 1}：问的那些词命中了多少，越稀罕的词越算数。
    「时候」这种到处都有的词，单独撞上一个不值什么；车位号、人名撞上就很值。"""
    worth = {w: math.log(1 + (len(rows) + 1) / (1 + sum(w in words for _, words in rows))) for w in wanted}
    whole = sum(worth.values()) or 1
    return {key: sum(worth[w] for w in wanted & words) / whole for key, words in rows}


class NotReady(Exception):
    pass


class Index:
    def __init__(self, dsn, home, model):
        self._dsn, self._home, self._model = dsn, home, model
        self._lock = threading.Lock()
        self._vectors = None   # (编号, 矩阵)，对过账有变化就重读
        self._left = 0         # 头一次建索引还剩几个文件
        with self._pg() as c:
            c.execute(SCHEMA)

    def _pg(self):
        return psycopg.connect(self._dsn, connect_timeout=3)

    def sync(self):
        """和文件对账：变了的重切，没了的删掉。每次查之前都对，所以刚在页面上改的也找得到。"""
        with self._lock:
            now = self._home.versions()
            with self._pg() as c:
                had = dict(c.execute("select path, version from memory_index.files").fetchall())
            changed = [p for p, v in now.items() if had.get(p) != v]
            gone = [p for p in had if p not in now]
            self._left = len(changed)
            with ThreadPoolExecutor(READERS) as readers:
                for path, text in zip(changed, readers.map(self._home.read, changed)):
                    self._store(path, now[path], text or "")
                    self._left -= 1
            if gone:
                with self._pg() as c:
                    c.execute("delete from memory_index.files where path = any(%s)", (gone,))
            if changed or gone or self._vectors is None:
                self._vectors = self._load_vectors()
            return {"files": len(now), "changed": len(changed), "gone": len(gone)}

    def _store(self, path, version, text):
        pieces = split(text)
        vectors = self._model.passages([body for *_, body in pieces])
        with self._pg() as c:
            c.execute("delete from memory_index.files where path = %s", (path,))
            c.execute("insert into memory_index.files values (%s, %s)", (path, version))
            for (first, last, body), vector in zip(pieces, vectors):
                c.execute("insert into memory_index.chunks (path, first_line, last_line, body, words, vector)"
                          " values (%s, %s, %s, %s, %s, %s)",
                          (path, first, last, body, sorted(tokens(body)), vector.tobytes()))

    def _load_vectors(self):
        with self._pg() as c:
            rows = c.execute("select id, vector from memory_index.chunks order by id").fetchall()
        matrix = np.frombuffer(b"".join(v for _, v in rows), np.float32).reshape(len(rows), -1) if rows else np.zeros((0, 384), np.float32)
        return [key for key, _ in rows], matrix

    def search(self, query, limit, among="memory"):
        """among：memory 用户的记忆和笔记；tasks 以前任务的回报。分开找，免得几百份回报把几条笔记淹了。"""
        if self._vectors is None and self._left:   # 头一次要几分钟，不让人干等
            raise NotReady(f"正在建索引，还剩 {self._left} 个文件")
        self.sync()
        keys, matrix = self._vectors
        likeness = dict(zip(keys, (matrix @ self._model.query(query)).tolist()))
        with self._pg() as c:
            rows = c.execute("select id, words from memory_index.chunks where starts_with(path, %s) = %s",
                             (TASKS, among == "tasks")).fetchall()
            share = word_share(tokens(query), [(key, set(words)) for key, words in rows if key in likeness])
            score = {key: likeness[key] + WORDS_WEIGHT * share[key] for key in share}
            best = sorted(score, key=score.get, reverse=True)[:limit]
            found = {r[0]: r[1:] for r in c.execute("select id, path, first_line, last_line, body from memory_index.chunks"
                                                    " where id = any(%s)", (best,)).fetchall()}
        return [{"path": path, "lines": [first, last], "text": body, "score": round(score[key], 3)}
                for key in best if key in found for path, first, last, body in [found[key]]]

    def stats(self):
        with self._pg() as c:
            files, chunks = c.execute("select (select count(*) from memory_index.files), (select count(*) from memory_index.chunks)").fetchone()
        return {"files": files, "chunks": chunks}
