"""把 MCP 服务器的工具接进主 agent（见 docs/mcp-support.md）。

用官方 mcp SDK + langchain-mcp-adapters。每个副本导入 graph.py 时各拉一遍
工具列表；之后每次工具调用由 adapter 新起一个会话（stdio server 即新起一个
进程），调用结束就退出。任何加载失败都只打日志，以零 MCP 工具继续。
"""
import asyncio
import json
import logging
import os
import re
import threading
from pathlib import Path

log = logging.getLogger(__name__)

BACKEND_DIR = Path(__file__).resolve().parents[2]
LOAD_TIMEOUT = 30  # 秒，每个 server 拉工具列表的上限（各 server 并行）
CALL_TIMEOUT = 60  # 秒，单次工具调用的上限（含起进程）


def load_config():
    """返回 (配置文件路径, server 映射)；一个文件都没有时返回 (None, {})。
    MCP_CONFIG 一旦设了就只认它，文件不存在算配置错误，不往下找。"""
    explicit = os.environ.get("MCP_CONFIG", "").strip()
    if explicit:
        path = Path(explicit).expanduser()
    else:
        path = next((p for p in (BACKEND_DIR / "mcp.local.json",
                                 BACKEND_DIR / "mcp.json") if p.exists()), None)
        if path is None:
            return None, {}
    servers = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(servers, dict):
        raise ValueError(f"{path} 顶层应是 server 名到连接配置的映射")
    return path, servers


def _describe(exc):
    """anyio 会把真正的原因包进 ExceptionGroup，拆开取叶子。"""
    if isinstance(exc, BaseExceptionGroup):
        return "；".join(_describe(e) for e in exc.exceptions)
    return f"{type(exc).__name__}: {exc}"


def _guard(gate, ungated):
    """每次 MCP 调用的外壳：先过审批闸门，再把传输层错误变成错误结果。
    server 自己报的错（isError）adapter 会交给模型；进程退出、连不上、超时
    这些它会直接抛出、打断整个 run，所以在这里接住并如实返回。"""
    from mcp.types import AudioContent, CallToolResult, TextContent

    def error(text):
        return CallToolResult(isError=True,
                              content=[TextContent(type="text", text=text)])

    async def intercept(request, handler):
        name = f"{request.server_name}.{request.name}"
        if (request.server_name, request.name) not in ungated:
            content = name + " " + json.dumps(request.args, ensure_ascii=False,
                                              sort_keys=True)
            # 闸门要同步查 PG，放到线程里；它的 interrupt 必须原样抛出去
            refusal = await asyncio.to_thread(gate, "mcp_tool", content)
            if refusal:
                return error(refusal)
        try:
            result = await asyncio.wait_for(handler(request), CALL_TIMEOUT)
        except TimeoutError:
            return error(f"MCP 工具 {name} 调用失败：{CALL_TIMEOUT} 秒内没有完成。")
        except Exception as exc:
            log.warning("MCP 工具 %s 调用失败：%s", name, _describe(exc))
            return error(f"MCP 工具 {name} 调用失败：{_describe(exc)}")
        # adapter 遇到音频会抛异常，换成一句说明
        result.content = [
            TextContent(type="text", text=f"[音频内容 {c.mimeType}，暂不支持]")
            if isinstance(c, AudioContent) else c for c in result.content]
        return result

    return intercept


async def _fetch(servers, guard):
    from langchain_mcp_adapters.client import MultiServerMCPClient

    async def one(name, conn):
        # 一个 server 一个 client：某个的配置写坏了不连累别的
        try:
            client = MultiServerMCPClient({name: conn}, tool_interceptors=[guard])
            return await asyncio.wait_for(client.get_tools(), LOAD_TIMEOUT)
        except Exception as exc:
            log.warning("MCP server %s 加载失败，跳过：%s", name, _describe(exc))
            return []

    results = await asyncio.gather(*(one(n, c) for n, c in servers.items()))
    return dict(zip(servers, results))


def load_mcp_tools(taken, gate):
    """拉全部 MCP 工具，返回 {server 名: [工具]}，绝不抛异常。
    taken 是已占用的工具名，撞名的 MCP 工具改叫 mcp_<server名>_<原名>；
    gate(action, content) 是审批闸门，返回字符串表示拒绝。"""
    try:
        path, servers = load_config()
        if not servers:
            log.info("没有 MCP 配置，以零 MCP 工具继续")
            return {}
        ungated = set()
        guard = _guard(gate, ungated)
        box = {}

        def run():
            try:
                box["tools"] = asyncio.run(_fetch(servers, guard))
            except Exception as exc:
                box["error"] = exc

        # 导入时所在线程可能已有事件循环，另起线程跑自己的
        worker = threading.Thread(target=run, name="mcp-load", daemon=True)
        worker.start()
        worker.join(LOAD_TIMEOUT + 15)
        if "tools" not in box:
            raise box.get("error") or TimeoutError("拉取 MCP 工具超时")

        names, out = set(taken), {}
        for server, tools in box["tools"].items():
            out[server] = []
            for t in tools:
                meta = t.metadata or {}
                # 与现有工具一致：只读的不设闸，其余（含没标注的）都过闸
                if meta.get("readOnlyHint") and not meta.get("openWorldHint"):
                    ungated.add((server, t.name))
                if t.name in names:
                    t.name = re.sub(r"[^a-zA-Z0-9_-]", "_", f"mcp_{server}_{t.name}")
                    if t.name in names:
                        log.warning("MCP 工具 %s 加前缀后仍重名，跳过", t.name)
                        continue
                names.add(t.name)
                out[server].append(t)
            log.info("MCP server %s（%s）：%d 个工具 %s", server, path.name,
                     len(out[server]), [t.name for t in out[server]])
        return out
    except Exception as exc:
        log.warning("MCP 加载失败，以零 MCP 工具继续：%s", _describe(exc))
        return {}
