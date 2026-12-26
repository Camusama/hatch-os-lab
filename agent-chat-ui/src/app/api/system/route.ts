import { NextRequest, NextResponse } from "next/server";
import { execFile } from "child_process";
import { promisify } from "util";
import fs from "fs/promises";
import os from "os";
import path from "path";

/**
 * 设置页的数据聚合（服务端）：把复刻栈各部分的真实状态汇到一处。
 * 数据源都是本机回环上的自家服务与 docker：edge、控制面、LangGraph 后端、
 * hatch-os-lab 的账本文件与检查点库。任何一处不可达都返回 null，
 * 设置页对应区块显示“不可达”，不让整个页面崩。
 * 这里不经手任何凭证明文：安全盒条目仍只走 /api/vault。
 */
const EDGE = process.env.EDGE_URL ?? "http://localhost:18080";
const CP = process.env.CONTROLPLANE_URL ?? "http://localhost:19090";
const LG = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:2024";
const LAB = process.env.HATCH_LAB_DIR ?? path.join(os.homedir(), "hatch-os-lab");
const BACKEND_DIR =
  process.env.AGENT_BACKEND_DIR ?? path.join(os.homedir(), "agent-backend");
const run = promisify(execFile);
const DOCKER_ENV = {
  ...process.env,
  PATH: `/opt/homebrew/bin:${process.env.PATH ?? ""}`,
};

async function jget(url: string) {
  try {
    const r = await fetch(url, { signal: AbortSignal.timeout(3500) });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

async function vaultCount(): Promise<number | null> {
  try {
    const base = process.env.VAULT_ADMIN_URL ?? "http://localhost:18081";
    const r = await fetch(`${base}/admin/entries`, {
      headers: { "X-Admin-Token": process.env.VAULT_ADMIN_TOKEN ?? "" },
      signal: AbortSignal.timeout(3500),
    });
    if (!r.ok) return null;
    const d = await r.json();
    return (d.entries ?? []).length;
  } catch {
    return null;
  }
}

async function edgeSandbox(path: string) {
  try {
    const r = await fetch(`${EDGE}${path}`, {
      headers: {
        "X-Main-Agent-Token": process.env.MAIN_AGENT_TOKEN ?? "",
      },
      signal: AbortSignal.timeout(3500),
    });
    return r.ok ? await r.json() : null;
  } catch {
    return null;
  }
}

const LOG_FILES: Record<string, string> = {
  backend: "/tmp/langgraph-dev.log",
  frontend: "/tmp/chat-ui.log",
  tunnel: "/tmp/cloudflared-replica.log",
};

async function readLogs(source: string) {
  // 日志源白名单：宿主机进程读 /tmp 日志文件；实验室容器只允许
  // 当前 compose ps 里真实存在的名字，杜绝任意参数注入
  try {
    if (source in LOG_FILES) {
      const text = await fs.readFile(LOG_FILES[source], "utf-8");
      return { source, lines: text.split("\n").slice(-150) };
    }
    const ps = await dockerJson(["compose", "ps", "--format", "json"]);
    const names = (ps ?? []).map((c: any) => c.Name);
    if (!names.includes(source))
      return { source, error: "unknown log source" };
    const { stdout, stderr } = await run(
      "docker",
      ["logs", "--tail", "150", source],
      { cwd: LAB, env: DOCKER_ENV, timeout: 8000, maxBuffer: 4 * 1024 * 1024 },
    );
    return { source, lines: (stdout + stderr).split("\n").slice(-150) };
  } catch (e) {
    return { source, error: String(e) };
  }
}

async function edgeSkills() {
  // 主 agent 的技能库在 sandbox 里，只能经 edge 的主 agent 通道看
  try {
    const r = await fetch(`${EDGE}/sandbox/skills`, {
      headers: {
        "X-Main-Agent-Token": process.env.MAIN_AGENT_TOKEN ?? "",
      },
      signal: AbortSignal.timeout(3500),
    });
    return r.ok ? (await r.json()).skills ?? [] : null;
  } catch {
    return null;
  }
}

async function sqliteThreadIds(): Promise<string[]> {
  // 线程列表的真正数据源是 SQLite 检查点库：dev 服务器自己的
  // 线程索引是内存的，重启就丢；从库里读才完整（这正是落盘的意义）
  try {
    const db = path.join(BACKEND_DIR, "data", "checkpoints.db");
    const { stdout } = await run(
      "python3",
      [
        "-c",
        "import sqlite3,sys,json; c=sqlite3.connect(sys.argv[1]); print(json.dumps([r[0] for r in c.execute('SELECT DISTINCT thread_id FROM checkpoints')]))",
        db,
      ],
      { timeout: 8000 },
    );
    return JSON.parse(stdout);
  } catch {
    return [];
  }
}

async function jpost(url: string, body: unknown) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(8000),
  });
  if (!r.ok) throw new Error(`${url} -> ${r.status}`);
  return r.json();
}

async function dockerJson(args: string[]) {
  try {
    const { stdout } = await run("docker", args, {
      cwd: LAB,
      env: DOCKER_ENV,
      timeout: 8000,
    });
    return stdout
      .split("\n")
      .filter((x) => x.trim())
      .map((x) => JSON.parse(x));
  } catch {
    return null;
  }
}

export async function GET(req: NextRequest) {
  const logsSource = req.nextUrl.searchParams.get("logs");
  if (logsSource) {
    return NextResponse.json(await readLogs(logsSource));
  }
  const [
    backendOk,
    edgeHealth,
    policy,
    audit,
    inbox,
    receivedBob,
    receivedAlice,
    connections,
    containers,
    volumesRaw,
    threads,
    skills,
    dbThreadIds,
    loginagentHealth,
    vaultEntries,
    sbJournal,
    sbSessions,
    sbProcesses,
  ] = await Promise.all([
    jget(`${LG}/ok`),
    jget(`${EDGE}/health`),
    jget(`${EDGE}/policy`),
    jget(`${EDGE}/audit`),
    jget(`${EDGE}/inbox`),
    jget(`${EDGE}/received-bob`),
    jget(`${EDGE}/received-alice`),
    jget(`${CP}/connections`),
    dockerJson(["compose", "ps", "--format", "json"]),
    dockerJson(["volume", "ls", "--format", "{{json .}}"]),
    jpost(`${LG}/threads/search`, { limit: 50 }).catch(() => null),
    edgeSkills(),
    sqliteThreadIds(),
    jget(`${EDGE}/loginagent-health`),
    vaultCount(),
    edgeSandbox("/sandbox/journal"),
    edgeSandbox("/sandbox/sessions"),
    edgeSandbox("/sandbox/processes"),
  ]);

  let orchestrator: unknown = null;
  try {
    orchestrator = JSON.parse(
      await fs.readFile(path.join(LAB, "agent", "state.json"), "utf-8"),
    );
  } catch {
    orchestrator = null;
  }
  let checkpointDbBytes: number | null = null;
  try {
    checkpointDbBytes = (
      await fs.stat(path.join(BACKEND_DIR, "data", "checkpoints.db"))
    ).size;
  } catch {
    checkpointDbBytes = null;
  }

  const inboxList: any[] = inbox?.inbox ?? [];
  const byFrom: Record<string, number> = {};
  for (const m of inboxList) byFrom[m.from ?? "bob"] = (byFrom[m.from ?? "bob"] ?? 0) + 1;

  return NextResponse.json({
    health: {
      backend: !!backendOk,
      edge: !!edgeHealth,
      controlPlane: !!connections,
      sandbox: skills !== null,
      loginagent: !!loginagentHealth,
    },
    sandboxSkills: skills,
    sandboxDetail: {
      journal: sbJournal?.entries ?? null,
      sessions: sbSessions?.sessions ?? null,
      processes: sbProcesses?.processes ?? null,
    },
    policy: policy?.policy ?? null,
    auditTail: (audit?.audit ?? []).slice(-15).reverse(),
    inbox: { total: inboxList.length, byFrom },
    received: {
      bob: receivedBob?.received ?? [],
      alice: receivedAlice?.received ?? [],
    },
    connections: connections?.connections ?? null,
    containers: (containers ?? []).map((c: any) => ({
      name: c.Name,
      service: c.Service,
      state: c.State,
      status: c.Status,
    })),
    volumes: (volumesRaw ?? []).map((v: any) => v.Name).filter(Boolean),
    orchestrator,
    threads: (() => {
      // 后端搜索结果 ∪ SQLite 检查点库里的线程（后者重启不丢）
      const byId = new Map<string, any>();
      for (const t of threads ?? [])
        byId.set(t.thread_id, {
          id: t.thread_id,
          createdAt: t.created_at,
          updatedAt: t.updated_at,
          status: t.status,
        });
      for (const id of dbThreadIds)
        if (!byId.has(id)) byId.set(id, { id, fromDb: true });
      return [...byId.values()];
    })(),
    checkpointDbBytes,
    vaultEntries,
  });
}

export async function POST(req: NextRequest) {
  const { action, connection, threadId } = await req.json();
  try {
    if (action === "quarantine" || action === "restore") {
      const r = await jpost(`${CP}/connections/${connection}/${action}`, {});
      return NextResponse.json(r);
    }
    if (action === "delete-thread") {
      const r = await fetch(`${LG}/threads/${threadId}`, { method: "DELETE" });
      return NextResponse.json({ deleted: r.ok });
    }
    return NextResponse.json({ error: "unknown action" }, { status: 400 });
  } catch (e) {
    return NextResponse.json({ error: String(e) }, { status: 502 });
  }
}
