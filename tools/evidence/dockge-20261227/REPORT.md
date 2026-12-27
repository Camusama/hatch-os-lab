# Dockge 安装报告 (2026-12-27)

## 结论
Dockge 已装进 VM-B (/Volumes/Homelab/colima)，容器 dockge Up (healthy)，http://localhost:5001 返回「Create your admin account」初始化页，管理员账号未代建，由用户首次打开时自设。

## compose.yaml 全文 (/Volumes/Homelab/dockge/compose.yaml)
```yaml
services:
  dockge:
    image: louislam/dockge:1
    container_name: dockge
    restart: unless-stopped
    ports:
      - 5001:5001
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - ./data:/app/data
      # stacks dir = parent of the existing homelab stack; same path inside and outside (Dockge requirement)
      - /Volumes/Homelab:/Volumes/Homelab
    environment:
      - DOCKGE_STACKS_DIR=/Volumes/Homelab
```

## 挂载落点
- /var/run/docker.sock → VM-B 内 docker.sock（只连 VM-B）
- ./data → /app/data (/Volumes/Homelab/dockge/data)
- /Volumes/Homelab → /Volumes/Homelab（路径内外一致），DOCKGE_STACKS_DIR=/Volumes/Homelab。现有栈 /Volumes/Homelab/stack/docker-compose.yml 位于其子目录 stack/，故会被识别。
- 注意：compose 里 project name 是 homelab，而 Dockge 按目录名把它当作栈 "stack"，可能显示为未完全匹配的栈；本次未改现有 compose 文件。

## 验证 (所有 docker 命令均显式带 DOCKER_HOST)
```
dockge  Up 32 seconds (healthy)
uptime-kuma  Up 10 hours (healthy)
cadvisor  Up 10 hours (healthy)
prometheus  Up 10 hours
wg-easy  Up 10 hours (healthy)
caddy  Up 10 hours
node-exporter  Up 10 hours
grafana  Up 10 hours
homeassistant  Up 10 hours

2026-12-27T22:05:25Z [SERVER] INFO: Server Type: HTTP
2026-12-27T22:05:25Z [SERVER] INFO: Data Dir: ./data/
2026-12-27T22:05:25Z [DB] WARN: ENOENT: no such file or directory, open 'data/db-config.json'
2026-12-27T22:05:25Z [DB] INFO: Database Type: sqlite
2026-12-27T22:05:25Z [SERVER] INFO: Connected to the database
2026-12-27T22:05:25Z [SERVER] INFO: JWT secret is not found, generate one.
2026-12-27T22:05:25Z [SERVER] INFO: Stored JWT secret into database
2026-12-27T22:05:25Z [SERVER] INFO: No user, need setup
2026-12-27T22:05:25Z [SERVER] INFO: Listening on 5001
2026-12-27T22:05:46Z [AUTH] INFO: Origin is not set, IP: ::ffff:172.25.0.1
2026-12-27T22:05:46Z [SERVER] INFO: Socket connected (direct)
2026-12-27T22:05:46Z [SERVER] INFO: Redirect to setup page

curl http://localhost:5001 -> 200
```
- 现有 8 个容器 Up 时长仍为 10 小时，未停/重启/改动。日志仅有 db-config.json ENOENT 的首次启动 WARN，无 ERROR。
- 初始化页截图：dockge-init-page.png
- 访问地址：http://localhost:5001
