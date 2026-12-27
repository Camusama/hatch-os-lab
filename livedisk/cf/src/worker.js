// hatch-fs: API-layer FS state service on Cloudflare Durable Objects + R2.
//
// One volume = one Durable Object. The DO's built-in SQLite storage holds the
// volume's metadata: a generation chain (each write/rollback creates a new
// generation pointing at its parent, like git), per-file rows keyed by
// (path, generation), and named checkpoints. File bytes live in R2 as
// content-addressed immutable blocks: 1 MiB chunks, sha256 hex names,
// key = cf-fs/blocks/<sha[0:2]>/<sha> — the same convention as the local
// livedisk (livedisk/v1/vol/meta.go), under a cf-fs/ prefix.
//
// Because only the DO ever writes its SQLite, and the DO runtime serializes
// requests to one object, the local livedisk's single-writer machinery
// (head CAS, lease heartbeat, anti-double-mount flock) is unnecessary here:
// generation assignment and the head pointer are plain SQLite updates inside
// one serialized handler. See docs/cf-fs-service.md for the full comparison.

const BLOCK_SIZE = 1 << 20; // 1 MiB, same as local livedisk
const BLOCK_PREFIX = "cf-fs/blocks/";

function blockKey(hash) {
  return BLOCK_PREFIX + hash.slice(0, 2) + "/" + hash;
}

async function sha256hex(data) {
  const digest = await crypto.subtle.digest("SHA-256", data);
  return [...new Uint8Array(digest)]
    .map((b) => b.toString(16).padStart(2, "0"))
    .join("");
}

function json(obj, status = 200) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "content-type": "application/json" },
  });
}

function err(message, status = 400) {
  return json({ ok: false, error: message }, status);
}

function normPath(p) {
  if (!p) return "/";
  if (!p.startsWith("/")) p = "/" + p;
  // Collapse duplicate slashes and reject traversal.
  const parts = p.split("/").filter((s) => s.length > 0);
  if (parts.some((s) => s === "." || s === "..")) return null;
  return "/" + parts.join("/");
}

export class VolumeDO {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.sql = ctx.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT);
      CREATE TABLE IF NOT EXISTS gens (
        gen INTEGER PRIMARY KEY,
        parent INTEGER,
        note TEXT,
        created_at INTEGER
      );
      CREATE TABLE IF NOT EXISTS files (
        path TEXT NOT NULL,
        gen INTEGER NOT NULL,
        size INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        blocks TEXT NOT NULL,
        deleted INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (path, gen)
      );
      CREATE TABLE IF NOT EXISTS checkpoints (
        name TEXT PRIMARY KEY,
        gen INTEGER NOT NULL,
        created_at INTEGER
      );
    `);
    // Serialize mutating operations inside the DO. The runtime is
    // single-threaded, but awaits on R2 would otherwise let two writes
    // interleave between "read next_gen" and "commit".
    this._tail = Promise.resolve();
  }

  serialize(fn) {
    const run = this._tail.then(fn, fn);
    this._tail = run.then(
      () => {},
      () => {}
    );
    return run;
  }

  metaGet(k) {
    const rows = [...this.sql.exec("SELECT v FROM meta WHERE k = ?", k)];
    return rows.length ? rows[0].v : null;
  }

  metaSet(k, v) {
    this.sql.exec(
      "INSERT INTO meta(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
      k,
      v
    );
  }

  headGen() {
    const v = this.metaGet("head_gen");
    return v === null ? 0 : parseInt(v, 10);
  }

  // Ancestor chain of a generation, newest first, following parent links.
  ancestors(gen) {
    const chain = [];
    let g = gen;
    const seen = new Set();
    while (g !== null && g !== undefined && g > 0 && !seen.has(g)) {
      seen.add(g);
      chain.push(g);
      const rows = [
        ...this.sql.exec("SELECT parent FROM gens WHERE gen = ?", g),
      ];
      if (!rows.length) break;
      g = rows[0].parent;
    }
    return chain;
  }

  // The visible row for a path at generation `atGen`: the row written by the
  // nearest ancestor generation (including atGen itself).
  visibleRow(path, atGen) {
    for (const g of this.ancestors(atGen)) {
      const rows = [
        ...this.sql.exec(
          "SELECT path, gen, size, sha256, blocks, deleted FROM files WHERE path = ? AND gen = ?",
          path,
          g
        ),
      ];
      if (rows.length) return rows[0];
    }
    return null;
  }

  // All visible files at a generation: walk the chain newest-first and keep
  // the first row seen per path.
  visibleFiles(atGen) {
    const byPath = new Map();
    for (const g of this.ancestors(atGen)) {
      const rows = [
        ...this.sql.exec(
          "SELECT path, gen, size, sha256, blocks, deleted FROM files WHERE gen = ?",
          g
        ),
      ];
      for (const r of rows) {
        if (!byPath.has(r.path)) byPath.set(r.path, r);
      }
    }
    return [...byPath.values()].filter((r) => !r.deleted);
  }

  newGeneration(parent, note) {
    const v = this.metaGet("next_gen");
    const gen = (v === null ? 0 : parseInt(v, 10)) + 1;
    this.sql.exec(
      "INSERT INTO gens(gen, parent, note, created_at) VALUES(?, ?, ?, ?)",
      gen,
      parent,
      note || "",
      Date.now()
    );
    this.metaSet("next_gen", String(gen));
    this.metaSet("head_gen", String(gen));
    return gen;
  }

  async fetch(request) {
    const url = new URL(request.url);
    const route = url.pathname;
    try {
      if (route === "/init" && request.method === "POST") {
        const { name } = await request.json();
        return this.serialize(async () => {
          if (this.metaGet("created_at") === null) {
            this.metaSet("name", name || "");
            this.metaSet("created_at", String(Date.now()));
            this.metaSet("head_gen", "0");
            this.metaSet("next_gen", "0");
          }
          return json({ ok: true, volume: this.metaGet("name"), generation: this.headGen() });
        });
      }

      if (route === "/info" && request.method === "GET") {
        const files = this.visibleFiles(this.headGen());
        const cps = [...this.sql.exec("SELECT name, gen FROM checkpoints ORDER BY name")];
        return json({
          ok: true,
          volume: this.metaGet("name"),
          generation: this.headGen(),
          generations: parseInt(this.metaGet("next_gen") || "0", 10),
          files: files.length,
          bytes: files.reduce((a, f) => a + f.size, 0),
          checkpoints: cps.map((c) => ({ name: c.name, generation: c.gen })),
          block_size: BLOCK_SIZE,
        });
      }

      if (route === "/list" && request.method === "GET") {
        let prefix = normPath(url.searchParams.get("prefix") || "/");
        if (prefix === null) return err("bad prefix");
        if (prefix !== "/") prefix += "/";
        const genParam = url.searchParams.get("gen");
        const atGen = genParam ? parseInt(genParam, 10) : this.headGen();
        const files = this.visibleFiles(atGen);
        const entries = [];
        const dirs = new Set();
        for (const f of files) {
          if (!f.path.startsWith(prefix)) continue;
          const rest = f.path.slice(prefix.length);
          const slash = rest.indexOf("/");
          if (slash === -1) {
            entries.push({
              type: "file",
              path: f.path,
              size: f.size,
              sha256: f.sha256,
              generation: f.gen,
            });
          } else {
            dirs.add(prefix + rest.slice(0, slash));
          }
        }
        for (const d of dirs) entries.push({ type: "dir", path: d });
        entries.sort((a, b) => a.path.localeCompare(b.path));
        return json({ ok: true, generation: atGen, prefix, entries });
      }

      if (route === "/file" && request.method === "GET") {
        const path = normPath(url.searchParams.get("path") || "");
        if (path === null || path === "/") return err("bad path");
        const genParam = url.searchParams.get("gen");
        const atGen = genParam ? parseInt(genParam, 10) : this.headGen();
        const row = this.visibleRow(path, atGen);
        if (!row || row.deleted) return err("not found", 404);
        const hashes = JSON.parse(row.blocks);
        const chunks = [];
        let total = 0;
        for (const h of hashes) {
          const obj = await this.env.BUCKET.get(blockKey(h));
          if (!obj) return err("block missing in R2: " + h, 500);
          const buf = await obj.arrayBuffer();
          chunks.push(buf);
          total += buf.byteLength;
        }
        const out = new Uint8Array(total);
        let off = 0;
        for (const c of chunks) {
          out.set(new Uint8Array(c), off);
          off += c.byteLength;
        }
        if (out.byteLength !== row.size) return err("size mismatch", 500);
        return new Response(out, {
          headers: {
            "content-type": "application/octet-stream",
            "x-fs-generation": String(row.gen),
            "x-fs-sha256": row.sha256,
            "x-fs-size": String(row.size),
          },
        });
      }

      if (route === "/file" && request.method === "PUT") {
        const path = normPath(url.searchParams.get("path") || "");
        if (path === null || path === "/") return err("bad path");
        const data = new Uint8Array(await request.arrayBuffer());
        return this.serialize(async () => {
          const fileSha = await sha256hex(data);
          const hashes = [];
          for (let off = 0; off < data.byteLength; off += BLOCK_SIZE) {
            const chunk = data.subarray(off, Math.min(off + BLOCK_SIZE, data.byteLength));
            const h = await sha256hex(chunk);
            hashes.push(h);
            const key = blockKey(h);
            const existing = await this.env.BUCKET.head(key);
            if (!existing) {
              await this.env.BUCKET.put(key, chunk, {
                customMetadata: { sha256: h },
              });
            }
          }
          if (data.byteLength === 0) {
            // Zero-length file: no blocks, sha256 of empty input above.
          }
          const gen = this.newGeneration(this.headGen(), "put " + path);
          this.sql.exec(
            "INSERT INTO files(path, gen, size, sha256, blocks, deleted) VALUES(?, ?, ?, ?, ?, 0)",
            path,
            gen,
            data.byteLength,
            fileSha,
            JSON.stringify(hashes)
          );
          return json({
            ok: true,
            path,
            generation: gen,
            size: data.byteLength,
            sha256: fileSha,
            blocks: hashes,
          });
        });
      }

      if (route === "/file" && request.method === "DELETE") {
        const path = normPath(url.searchParams.get("path") || "");
        if (path === null || path === "/") return err("bad path");
        return this.serialize(async () => {
          const row = this.visibleRow(path, this.headGen());
          if (!row || row.deleted) return err("not found", 404);
          const gen = this.newGeneration(this.headGen(), "delete " + path);
          this.sql.exec(
            "INSERT INTO files(path, gen, size, sha256, blocks, deleted) VALUES(?, ?, 0, '', '[]', 1)",
            path,
            gen
          );
          return json({ ok: true, path, generation: gen, deleted: true });
        });
      }

      if (route === "/checkpoint" && request.method === "POST") {
        const { name } = await request.json();
        if (!name) return err("name required");
        return this.serialize(async () => {
          const gen = this.headGen();
          this.sql.exec(
            "INSERT INTO checkpoints(name, gen, created_at) VALUES(?, ?, ?) ON CONFLICT(name) DO UPDATE SET gen = excluded.gen, created_at = excluded.created_at",
            name,
            gen,
            Date.now()
          );
          return json({ ok: true, checkpoint: name, generation: gen });
        });
      }

      if (route === "/checkpoints" && request.method === "GET") {
        const cps = [
          ...this.sql.exec("SELECT name, gen, created_at FROM checkpoints ORDER BY name"),
        ];
        return json({ ok: true, checkpoints: cps });
      }

      if (route === "/rollback" && request.method === "POST") {
        const body = await request.json();
        return this.serialize(async () => {
          let target;
          if (body.checkpoint) {
            const rows = [
              ...this.sql.exec("SELECT gen FROM checkpoints WHERE name = ?", body.checkpoint),
            ];
            if (!rows.length) return err("checkpoint not found", 404);
            target = rows[0].gen;
          } else if (typeof body.generation === "number") {
            target = body.generation;
          } else {
            return err("checkpoint or generation required");
          }
          // Rollback moves only the head pointer; history is untouched.
          // The next write's parent is this target, so the chain branches
          // like git instead of rewriting the past.
          this.metaSet("head_gen", String(target));
          return json({ ok: true, generation: target });
        });
      }

      return err("no such route: " + route, 404);
    } catch (e) {
      return err("internal: " + (e && e.message ? e.message : String(e)), 500);
    }
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (url.pathname === "/" || url.pathname === "/health") {
      return json({ ok: true, service: "hatch-fs", version: 1 });
    }
    // Fail closed: no secret configured, no service.
    if (!env.API_KEY) return err("API_KEY secret not configured", 503);
    const auth = request.headers.get("authorization") || "";
    if (auth !== "Bearer " + env.API_KEY) return err("unauthorized", 401);

    const m = url.pathname.match(/^\/v1\/volumes\/([^/]+)(\/.*)?$/);
    if (!m) return err("not found", 404);
    const name = decodeURIComponent(m[1]);
    const rest = m[2] || "/";
    const id = env.VOLUMES.idFromName(name);
    const stub = env.VOLUMES.get(id);

    if (rest === "/" && request.method === "POST") {
      return stub.fetch("https://do/init", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ name }),
      });
    }
    if (rest === "/" && request.method === "GET") {
      return stub.fetch("https://do/info");
    }
    const allowed = ["/info", "/list", "/file", "/checkpoint", "/checkpoints", "/rollback"];
    if (allowed.includes(rest)) {
      const fwd = new Request("https://do" + rest + url.search, request);
      return stub.fetch(fwd);
    }
    return err("not found", 404);
  },
};
