# 架构分层与二次开发路线

版本：v1.0（2026-12-24）
范围：agent-chat-ui（前端 fork）+ 本仓库（LangGraph 后端）+ hatch-os-lab（安全盒）。
目的：先把“哪层归谁、能改多深、按什么顺序改”写死，再动手搭，
避免整套用了别人的运行时之后，不知道二开从哪下手。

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

## 二、四阶段路线

每阶段结束都是一个能跑、能演示、可停的状态。不跳级。

### 阶段一：黑盒期（先跑通）

- 后端只写图：一个带 `messages` 状态的图 + 一个演示工具
  `check_order`：干活前必须“登录”目标站点。
- 工具内部不碰凭证：它调 hatch-os-lab 的 loginagent 完成填充，
  只拿回 {filled, username_hint}。agent 全程见不到明文。
- 运行：`langgraph dev`（:2024）+ 前端 `pnpm dev`（:3000），
  前端填 http://localhost:2024、图名 agent。
- 验收：浏览器里对话触发工具，前端能看到工具调用过程；
  在全部进程日志里 grep 演示密码明文，零命中。

### 阶段二：图层二开（agent 本体）

- 自己的状态设计（不止 messages：加业务字段、reducer 语义）。
- 工具集成型：多工具、子图拆分、条件路由。
- 中断审批：敏感工具执行前用 interrupt 停住，等前端人工批准再继续
  （与 hatch lab 里 sentinel 的审批卡是同一个思想，两边对照着学）。
- 验收：前端能演示一次“agent 提议 → 人工批准 → 继续执行”全流程。

### 阶段三：服务面二开（管道开始姓自己的姓）

- auth 换成自己的：先用简单的自有令牌，再考虑把安全盒的
  “一次性令牌 + origin 绑定”思想搬过来做实验。
- http.app 挂自定义路由：比如一个 /vault/status 只读状态页，
  数据来自 hatch-os-lab 的审计接口。
- checkpointer 换 Postgres 实现，thread 跨重启可恢复。
- 验收：未带自有令牌的请求被拒；自定义路由可用；
  重启服务后旧 thread 能续聊。

### 阶段四：换壳期（可选，想深挖再做）

- 照第 3 层契约，自己实现一个迷你 Agent Server
  （只需前端实际用到的子集：threads 建删查、runs/stream、state 读），
  顶掉官方 Server，前端零改动。
- 这一步的意义是把管道层也吃透，和 hatch-os-lab 复刻
  Muse Network 是同一种学法。不做也不影响前三阶段的成果。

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

## 四、仓库地图

| 仓库 | 角色 | 备注 |
|---|---|---|
| Camusama/agent-chat-ui | 前端（fork 自 langchain-ai） | Next.js，pnpm，原样用为主 |
| Camusama/agent-backend | 本仓库：图 + langgraph.json + 本文档 | Python，阶段一至三的主战场 |
| Camusama/hatch-os-lab | 安全盒与 Muse Network 教学实现 | authd v2 + loginagent 已验收 |

## 五、运行备忘

- 后端：`pip install "langgraph-cli[inmem]"` 后 `langgraph dev`
  （默认 :2024，免 Docker、热重载；状态在内存，重启即清，
  这是 dev 模式的已知行为，不是 bug）。
- 类生产验证才用 `langgraph up`（Docker，:8123，官方已标 Deprecated，
  仅作对照）；不要在阶段一纠结它。
- 模型接口走环境变量，key 由用户本人在 .env 里填，不经任何 agent 之手。
