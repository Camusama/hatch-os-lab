# 撤下 api.896324.xyz（2026-12-29）

**结论：已删，复刻栈的公网入口只剩 `replica.896324.xyz`。** 前端和后端照常工作。用户本人在动手前确认过。

## 原值（以后要加回就照这个）

| 项 | 原值 |
|---|---|
| DNS 记录 | `api.896324.xyz`，CNAME → `<muse-replica 的隧道 ID>.cfargotunnel.com`，开着 Cloudflare 代理，TTL 自动，无备注 |
| 隧道转发规则 | `hostname: api.896324.xyz` → `service: http://127.0.0.1:2024`，没有 path 限制 |
| 本机端口 | 2024，后端入口（caddy） |

隧道 ID 在本机 `~/.cloudflared/config.yml` 第一行。改前的整份配置留在 `~/.cloudflared/config.yml.bak-20261229-api`。

加回：
1. 在 `~/.cloudflared/config.yml` 最后那条 404 规则之前，加回上面的转发规则；
2. `cloudflared tunnel route dns muse-replica api.896324.xyz`；
3. `launchctl kickstart -k gui/$(id -u)/com.cloudflare.cloudflared.replica`。

## 删前的引用检查

- 前端配置：浏览器走同源的 `/api`，前端服务端走 `http://localhost:2024`，都不经过这个域名。
- 全仓库搜 `api.896324`（不含依赖目录、`.git` 和 `livedisk/`）：只有 README 的一句说明，以及安全报告和它的探测脚本。没有在用的引用。
- 本机登录自启项：没有引用。
- 查不到的：仓库以外的工具有没有在用这个网址。

## 删后实测（15:42–15:45，太平洋时间）

| 测什么 | 结果 |
|---|---|
| `api` 解析 | 1.1.1.1、8.8.8.8 都回答没有这个域名（NXDOMAIN）。刚删完时还返回过旧地址，随后消失 |
| 旧地址缓存还在时访问 `api` | 404，隧道不再转给后端 |
| 区内指向这条隧道的记录 | 只剩 `replica`，没有泛解析 |
| `replica` 不登录 | 首页转到登录页；`/api/threads` 401 |
| `replica` 登录后 | 页面打开，发消息问 31×17，答 527 |
| 本机 :3080 | 发消息问 23×19，答 437；页面请求只到 `localhost:3080`。`local-3080-reply.jpg` |
| 本机后端 :2024 | `/ok` 200 |

## 影响

- 隧道在 15:42:16 重启一次。随后第一次探测 `replica` 是 502，约 2 秒后恢复。重启前隧道上没有进行中的请求。
- 截图右侧显示「读取中…」：测试用的浏览器页面在后台，面板在页面不可见时不读数据。同一个状态接口从 `replica` 直接请求是 200。
- 测试用的临时侧聊已删除。
- `security-basics-20261229/probe.sh` 是当时的探测脚本，没有改；重跑时 `api` 那几行会连不上，属正常。
