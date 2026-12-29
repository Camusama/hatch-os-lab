# 架构分层

代码在哪、每个文件管什么，看 [../README.md](../README.md) 的表；这里只讲为什么分成这几层。
整套系统（VM、sentinel、edge、家目录）的架构看仓库根的 README 与 docs/。

## 一、三层模型

整个栈切成三层。二开的自由度从上往下递减，但每一层都有明确的口子。

### 第 1 层：图（LangGraph 库，MIT 开源）

agent 的本体：状态 schema、节点、边、工具、子图、中断（interrupt）与
人工审批、检查点语义。这一层 100% 是本仓库的代码，官方运行时碰不到。
**二开 agent 行为，改的全在这一层。**

### 第 2 层：服务（LangGraph Agent Server，包名 langgraph-api，Elastic License 2.0）

管道层：threads / runs / 流式输出 / 任务队列 / 持久化 / assistants 管理 /
cron / store。它是官方成品，不是本仓库的代码，但留了三个正规扩展点
（均见官方文档与 langgraph.json 配置参考）：

- **auth**：`langgraph.json` 的 `auth.path` 指向自己的
  `langgraph_sdk.Auth` 对象。每个请求先过自己的认证；
  还能按资源写授权处理器（`@auth.on.threads.create` 等），
  决定谁能看哪些 thread。
- **http.app**：把自己的 Starlette/FastAPI 应用挂在同一服务上
  （webhook、自定义接口）；另有一组 `disable_*` 开关可整组关掉
  内置路由（threads / runs / store / ui / mcp 等），
  还有 middleware 顺序、mount_prefix 等细调项。
- **存储可插拔**：checkpointer 与 store 是接口，可换自有实现
  （如自己的 PostgresSaver），或干脆把图嵌进自己的服务里跑。

许可证注意：本地 `langgraph dev` 免费；把 Agent Server 放到自己的
服务器上做生产用途需要 Enterprise license key。这是阶段四存在的理由。

### 第 3 层：协议（Agent Server 的 HTTP API 契约）

前端（agent-chat-ui、LangGraph Studio、官方 SDK）只依赖这套契约：
threads、runs/stream、state、store 的接口形状。契约有 OpenAPI 文档，
SDK 开源。**实现可以换，契约不变，前端零改动。**
这是整套架构的保险丝。

一句话总结：Server 是管道，不是脑子。用了它不等于放弃二开，
就像用了 Linux 内核不妨碍写驱动和换 init。

## 二、我们走到哪了

2026-12-24 定过四阶段路线，现状：

- **图层二开**：完成。工具、审批中断、子对话、协调器都是自己的代码，循环可换引擎（engines.py）。
- **服务面二开**：完成。登录门 `auth.py`、自定义接口 `/hub/*`、托管 Postgres 的 checkpointer，
  经 `langgraph.json` 的 auth / http.app / checkpointer 三个扩展点接入。
- **换壳**（自己实现 Agent Server）：没做，也不影响前两项。许可证要求见上。

## 三、安全盒的接入点（固定在图层工具内部）

```
用户 → agent-chat-ui → Agent Server → 图
                                      └─ 工具 check_order
                                            └─ loginagent /fill（hatch lab）
                                                  └─ authd request-use + redeem
                                      工具只收到 filled 与打码账号
```

规矩（与 hatch-os-lab 的规格一致，不因换栈而放松）：

- 图、Server、前端任何一层都不出现凭证明文；
- 演示一律用假凭证（沿用 demo-vault 的 bestbuy 假条目）；
- loginagent 对宿主机只开回环端口，供裸跑的后端调用，
  暴露面与 vault_admin 管理口同级。

## 四、代码内部的规矩

依赖只能从上往下：入口与接口 → 业务 → 策略与动 VM 的统一入口 → 客户端与库。

- 工具（tools/）只管说明和措辞：不写库、不直接碰 VM 后端、不自己过闸门。
- 决策是纯函数（policy/approval.py、policy/decisions.py 等）：调用方先查事实，它裁决，再由调用方写库。
- 动 VM 必经 `vmops.py`：授权和审计在那里，换哪个后端都一样。
- 对外的 HTTP 只在 `*_client.py`、`fetch.py`、`decide.py` 里发。
- 每张表只有固定几个文件能写。
- import 没有副作用，后台线程只由 `server.py` 启动。

都由 `tests/layers_tests.py` 守着，改乱了测试会红。

模型接口走环境变量，key 由用户本人在 .env 里填，不经任何 agent 之手。运行与部署见 ../README.md 和仓库 docs/runbook.md。
