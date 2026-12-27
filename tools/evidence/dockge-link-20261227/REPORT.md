# Dockge 入口加到 http://localhost/ 首页（2026-12-27）

## 只读确认（与诊断一致）
- 80 端口由 VM-B 的 `caddy` 容器提供；Caddyfile `:80 { root * /srv; file_server }`。
- compose 把 `/Volumes/Homelab/stack/site` 以只读挂载到 `/srv`，页面文件只有 `index.html`。

## 改动
- 改的文件：`/Volumes/Homelab/stack/site/index.html`
- 备份：`/Volumes/Homelab/stack/site/index.html.bak-20261227`
- 只在卡片网格末尾加了一条，沿用现有样式（名称 + 描述 + 端口行）：
  Dockge · http://localhost:5001 · “Compose 栈管理面板：网页里查看、启动、停止、编辑 docker compose 栈和容器日志。”
- 其他条目、布局未动。

## 生效方式
静态文件，Caddy 直接读盘，立即生效。没有 reload，没有重启/重建任何容器；kuma.db、/Volumes/Homelab/data、~/.colima-hatch 未碰。

## 验证
- `curl http://localhost/` 含 Dockge 条目。
- `1-homepage.png`：首页可见 Dockge 卡片。
- `2-dockge-setup.png`：真点卡片后跳到 http://localhost:5001/，显示 Dockge “Create your admin account” 初始化页。
