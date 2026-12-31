# MCP 服务器支持

在配置文件里登记一个 MCP（Model Context Protocol）服务器，它的工具
就会出现在主 agent 的工具集里，聊天中可以直接调用。协议部分全部用
开源实现，我们只写了加载、审批和错误处理（`agent-backend/src/agent/tools/mcp_tools.py`）。

## 开源组件与版本

| 组件 | 版本 | 用途 |
|---|---|---|
| `mcp`（官方 Python SDK） | 1.30.0 | 协议客户端 |
| `langchain-mcp-adapters` | 0.3.2 | 把 MCP 工具转成 LangChain 工具 |
| `@modelcontextprotocol/server-filesystem` | 2.6.0 | 示例 server（官方，经 npx 启动） |

### 版本冲突与处理

`langchain-mcp-adapters` 0.3.2（写本文时的最新版）要求 `mcp<2`，
`langgraph-api` 0.20.7 要求 `mcp>=2.3`，两者没有共同可用的版本。
选了 1.30.0，因为 langgraph-api 只有一处依赖这个 SDK：它自带的
`/mcp` 端点（把我们的图作为 MCP server 暴露给别人）。仓库里没有
代码用这个端点，已在 `langgraph.json` 里用 `"disable_mcp": true` 关掉。

由此有两点要注意：

- `uv pip check` 会一直报一条 langgraph-api 与 mcp 不匹配，属预期。
- 单独装 langgraph-cli 时会把 mcp 升到 2.x，adapter 随即无法导入。
  所以装完 CLI 后必须再跑一次 `uv sync --inexact`，把 mcp 换回锁定
  版本（步骤见 [runbook.md](runbook.md) 第 2 节，已在全新 venv 里验证）。

等 adapter 支持 mcp 2.x 后，可以去掉版本上限并重新打开该端点。

## 配置

加载顺序，取第一个存在的，不合并：

1. 环境变量 `MCP_CONFIG` 指定的文件。设了就只认它，文件不存在时
   记一条日志并以零 MCP 工具继续，不会往下找；
2. `agent-backend/mcp.local.json`：本机实际配置，不入库；
3. `agent-backend/mcp.json`：入库的示例，目录是占位符，要换成真实路径。

格式是 server 名到连接配置的映射，两种常用写法：

```json
{
  "filesystem": {
    "command": "npx",
    "args": ["-y", "@modelcontextprotocol/server-filesystem@2.6.0", "/绝对路径/mcp-share"],
    "transport": "stdio"
  },
  "some-remote": {
    "url": "https://example.com/mcp",
    "transport": "streamable_http"
  }
}
```

- 改完配置要重启副本才生效。
- stdio server 只继承 PATH、HOME 等少数环境变量，`.env` 里的密钥不会
  传给它；需要的变量写在该 server 的 `"env"` 里。
- node 由 nvm 管理时，建议在 `mcp.local.json` 里给 `command` 写 npx 的
  绝对路径，并用 `"env": {"PATH": ...}` 指到同一目录，这样不依赖启动
  集群的那个 shell。

## 行为

- **加载**：每个副本启动、装配主 agent（`graph.build_graph()`）时各拉一遍工具列表，4 个副本就是
  4 遍，属预期。各 server 并行加载，每个上限 30 秒；某个失败只跳过它
  自己，不影响主图和其他 server。
- **stdio 进程的生命周期**：adapter 默认为每次工具调用新建会话，所以
  server 进程**不是**随副本常驻，而是拉列表时起一次、之后每次调用起
  一次，用完即退。好处是崩溃不会留到下一次调用；代价是每次多一点启动
  时间（filesystem 实测约 0.35 秒），而且 server 不能靠进程内存在两次
  调用之间保留状态。副本停掉时没有 server 进程需要清理。
- **重名**：与现有工具或其他 MCP 工具重名时，改叫 `mcp_<server名>_<原名>`；
  不重名则保留原名。系统提示词里会列出当前的 MCP 工具。
- **错误**：server 报的错、进程中途退出、连不上、超时（单次 60 秒）都
  作为 error 状态的工具结果如实返回给模型，run 不会中断。
- **审批**：server 标注为只读（`readOnlyHint`，且未标 `openWorldHint`）的
  工具不设闸，其余包括没有标注的都走 `exec_gate`：ask 档弹审批卡，
  sealed 档拒绝，默认的 approve-for-me 档直接放行。只读标注由 server
  自己提供，所以只应登记信得过的 server。

## 示例：filesystem

共享目录是仓库根的 `mcp-share/`（没有入库，新环境要自己建），server
只能访问这个目录。它提供 18 个工具：

- 只读，不设闸（10）：read_file、read_text_file、read_media_file、
  read_multiple_files、list_directory、list_directory_with_sizes、
  directory_tree、search_files、get_file_info、list_allowed_directories
- 过审批闸门（8）：write_file、append_file、edit_file、create_directory、
  move_file、copy_file、delete_file、delete_directory

注意其中有删除工具，而默认档会放行，重要文件不要放进共享目录。

## 验收记录（2026-12-26）

**1. 聊天里真实调用**（经 LB :2024，thread `01a2b192-c426-770d-af37-e6fad2d3a19f`）。
提问：「用 MCP 的 filesystem 工具列一下共享目录里有什么，并读出
hello-mcp.txt 的内容。」工具调用与返回：

```
list_allowed_directories {}
  success: Allowed directories:\n/Users/marcusyang/hatch-os-lab/mcp-share
list_directory {"path": "/Users/marcusyang/hatch-os-lab/mcp-share"}
  success: [FILE] hello-mcp.txt
read_text_file {"path": "/Users/marcusyang/hatch-os-lab/mcp-share/hello-mcp.txt"}
  success: 你好，这是 hatch-os-lab 的 MCP 共享目录。
           这个文件由官方 filesystem MCP 服务器读出来，不经过 Sandbox，也不经过家目录 API。
           校验串：hatch-mcp-7f3a91
```

回复给出了同样的文件名与全文。

**2. 移走 mcp.local.json 后重启副本 2127**：回落到 `mcp.json`，占位目录
不存在，server 退出，副本照常启动。

```
2127 /ok: {"ok":true,"services":{"database":"skipped","core_api":"healthy"}}
[warning] MCP server filesystem 加载失败，跳过：McpError: Connection closed
[info   ] MCP server filesystem（mcp.json）：0 个工具 []
问：17 乘 23 等于多少？      答：17 乘 23 等于 391。
问：有没有 list_directory？  答：没有
```

恢复文件并重启后，工具回到 18 个。

**3. server 名与工具数**：配置里的 server 是 `['filesystem']`，拉到
`filesystem` 18 个，名单同上一节。

**附加：异常与审批**

| 场景 | 结果 |
|---|---|
| server 在调用中途退出（真实 run，测试用 server） | 工具结果 error：`MCP 工具 toy.die 调用失败：McpError: Connection closed`，模型如实转述 |
| 超时（测试时上限调到 5 秒） | `MCP 工具 toy.hang 调用失败：5 秒内没有完成。` |
| 命令不存在、端口连不上、缺 transport | 各自跳过，同一配置里正常的 server 不受影响 |
| 与现有的 sandbox_exec 重名 | 改名为 `mcp_toy_sandbox_exec`，可调用 |
| 读共享目录之外的 /etc/hosts | server 返回 `Access denied - path outside allowed directories` |
| ask 档调 write_file | 弹审批卡，批准后写入成功 |
| sealed 档调 write_file | `当前审批等级为 sealed，mcp_tool 类动作一律拒绝。` |

`streamable_http` 只测了连不上的情况，没有接过真实的远程 server。
