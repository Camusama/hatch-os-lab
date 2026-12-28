# 复刻版登录（Supabase Auth）：报告（2026-12-27）

**状态：GitHub 登录门已在 :3080 上线，本人已用 GitHub 真实登录。B1 后端部分通过，登录态下的页面点击待用户补。Google 按用户决定本次不接。**

## 改动面
| 面 | 文件 |
|---|---|
| 前端 | `src/app/login/page.tsx`（登录页）、`src/proxy.ts`（唯一的门，验 token 并给转发请求带上）、`src/lib/auth.ts`（规则） |
| 后端 | `src/agent/auth.py`（唯一的鉴权中间件，`langgraph.json` 改指向它） |
| 数据层 | `db/auth-rls.sql`（owner 列、RLS、回填）、`src/agent/db.py`（请求内切到受限角色） |

三处之外不得不动的：`api/hub`、`api/[..._path]`、`api/system` 三个转发路由要带 token；`resolve-api-url.ts` 支持同源地址；
`next.config.mjs` 放宽经过门的请求体上限；`voice/bot.py` 带内部令牌。界面业务组件和 `hub.py`、`graph.py` 没有改，也没有手写归属过滤。

## 哪些入口有门
| 入口 | 状态 |
|---|---|
| :3080 / 公网 replica 的页面 | 未登录跳 `/login`；静态资源（`/_next/`、favicon）和登录页公开 |
| :3080 的全部 `/api/*`（含安全存储） | 无 token 401，名单外 403 |
| LangGraph :2024、四个副本、公网 api 域名 | 可以直连，但同样要 token：401 / 403。只有 `GET /ok` 和 CORS 预检放行 |
| 本栈进程互调 | 走 `Internal` 令牌，只在 `.env` |
| 语音 callserver | 不归这道门管，用它自己的 `VOICE_API_TOKEN` |
| 语音 bot :7860、控制面 :19090、authd 写入面 :18081 | 没接这道门。前两个本机回环可直连；:18081 只在回环，另有管理口令 |
| edge :18088 | 没接这道门，监听所有网卡：`/policy`、`/audit`、`/inbox` 无凭证可读；sandbox 通道要主 agent 口令 |
| 旧前端 :3081 及其公网域名 | 经用户同意已停：进程关闭，隧道入口移除，域名返回 404 |

## provider 配置
- GitHub：已开启，回调正确；secret 只在 Supabase。Google：未开启；登录页按 Supabase 的开关显示入口，以后开启会自动出现。
- Site URL 为公网 replica；Redirect URLs 含 `http://localhost:3080/**` 和公网 replica。
- 自助注册关闭，邮箱登录关闭，允许手动绑定身份。

## UID 归属
- 主人账号只有一个，预先用白名单内、也是 GitHub 已验证主邮箱的那个地址建好；本人用 GitHub 首次登录后已自动并入：核对过 auth.users 只有一个用户，email 与 github 两个身份都在这一个 UID 下。
- 将来的 Google 用另一个白名单邮箱，不会自动并入：要先用 GitHub 登录，再在 `/login` 点「绑定 Google」。没绑定前会被拒，不会另起一份数据。
- 16 张业务表加了 `owner_uid` 和 RLS，存量全部回填到主人；public 下所有表都开了 RLS，anon / authenticated 的表权限已收回。
- **安全存储条目不在 Supabase**，在 authd 的加密文件里，没有 owner 列，只靠登录门保护。
- RLS 覆盖 `/hub/*` 请求；后台进程、LangGraph 自身的检查点读写、设置页的两个 Python 脚本用原连接角色，不受 RLS 约束，靠门拦住非主人。

## 免登时长（用户要求尽量长）
- Supabase 会话没有总时长和闲置上限；访问 token 1 小时一换，由 `proxy.ts` 自动续。
- 登录 cookie 每次打开页面都由服务端重新续满 400 天（浏览器上限）。用模拟签发端验证：token 过期 30 天后再打开，仍自动续上。
- 每个域名、每个浏览器各登录一次；清 cookie 或主动退出后要重新登录。

## 验收
| 项 | 结果 | 证据 |
|---|---|---|
| 未登录跳登录页、接口 401 | 过 | `1-login-page.png`、`no-token.txt` |
| 登录页有 GitHub 入口 | 过；Google 本次不接 | `1-login-page.png` |
| 名单外邮箱被拒 | 过 | `2-email-denied.png`、`stranger.txt` |
| 中间件 + RLS 测试（本地一次性库） | 43 项全过 | `agent-backend/tests/auth_tests.py` |
| 本人 GitHub 登录 | 过 | 用户自己登录；库里核对了 UID 和会话。原有对话是否都在，由用户自己看 |
| B1 后端部分 | 过：用内部令牌在临时侧聊跑清单原话，`sandbox_exec` 真实执行，得 1048576；新行归主人；侧聊已删 | `b1.txt` |
| B1 登录态页面点击 | **未测**：执行方的浏览器没有登录，待用户在页面上发一次 | |

## 其他
- `pnpm audit`：Next 16.4.3 有多条中危公告，16.4.5 修复；其中一条涉及「自托管并转发上游响应」，与这里的用法相近。本次未升级。

## 下半程核实（2026-12-27 23:00 后）：Google 未生效，按派单要求停下
派单说 GitHub、Google 都已建好并填进 Supabase。直接查 Supabase 线上状态的结果：

| 项 | GitHub | Google |
|---|---|---|
| `/auth/v1/settings` 开关 | `true` | **`false`** |
| `/auth/v1/authorize` | 302 到 GitHub，回调是本项目的 `/auth/v1/callback` | **400 `provider is not enabled`** |
| 绑定到主人 UID | 已绑定 | 没有 |
| 登录页 | 有入口 | 无入口（`3-login-page-google-off.png`） |

- 邮箱白名单：前后端一致，只有用户那两个邮箱。库里只有主人一个账号。
- **差在哪**：Supabase 的 Google provider 没有处于开启状态。公开接口看不到 Client ID / secret 是否填过，所以不能断定是没填，还是填了没开或没保存。Google 那边的回调地址也要等开启后才能验证。
- Redirect URLs 白名单这次没有重新读取，沿用上文记录。
- 开启后还要用户本人做一次：先用 GitHub 登录，再在 `/login` 点「绑定 Google」，两个入口才会落到同一个 UID。
- 验收电池第四轮**没有开始**，因此没有 `battery-round4-20261227/REPORT.md`。没有开过临时白名单或测试用户，没有改代码和配置。
