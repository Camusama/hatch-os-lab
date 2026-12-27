# Dockge 别名挂载（方案一）— 2026-12-27

## compose diff（/Volumes/Homelab/dockge/compose.yaml；备份 compose.yaml.bak-20261227）
```diff
@@ volumes
       - /Volumes/Homelab:/Volumes/Homelab
+      - /Volumes/Homelab/stack:/Volumes/Homelab/homelab
```
其余原样。只重建了 dockge 容器（DOCKER_HOST=unix:///Volumes/Homelab/colima/default/docker.sock，compose up -d）。

## 验证
| 项 | 结果 |
|---|---|
| dockge Up/healthy | ✅ Up, healthy |
| 容器内 ls /Volumes/Homelab/homelab/docker-compose.yml | ✅ 存在；cmp 与 stack 那份一致（SAME） |
| homelab 8 个容器改前/改后逐个对照 | ✅ caddy cadvisor grafana homeassistant node-exporter prometheus uptime-kuma wg-easy 全 Up，运行时长仍 10 小时（未重启） |
| http://localhost:5001 | ✅ 200 |
| 重启后日志无 ERROR | ⚠️ 未通过：约每 6 秒一条 `[GETSERVICESTATUSLIST] Error: spawn docker ENOENT`（docker compose ps --format json）。非 stack 扫描类错误，更像是已打开的 UI 页面在轮询某个 stack 状态。在容器内用 homelab/stack/dockge 三个目录做 cwd 分别 spawn docker compose，均成功（exit 0），docker 在 /usr/bin/docker。具体是哪个 stack 触发未查明；改前是否已有同样错误无法对比（容器已重建）。 |
| UI 里 homelab 是否 active 且能看容器 | 待用户目视 |

## 副作用
- 宿主机 /Volumes/Homelab/ 下多了一个空目录 `homelab`（Docker 为别名挂载点自动创建；stack 内文件未动）。
- 侧栏仍会留 inactive 的「stack」，属已知接受。
- 未碰：stack/docker-compose.yml、homelab 容器、kuma.db、/Volumes/Homelab/data、~/.colima-hatch。
