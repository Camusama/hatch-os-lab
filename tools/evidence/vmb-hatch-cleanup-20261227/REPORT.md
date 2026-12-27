# VM-B hatch-os-lab 旧容器清理 (2026-12-27)

DOCKER_HOST=unix:///Volumes/Homelab/colima/default/docker.sock

## 删前清单 (project=hatch-os-lab, 共 13 个, 无 Running, 安全闸通过)
- hatch-edge — Exited (137)
- 093c9760051d_hatch-runtime — Created
- hatch-fileserver — Created
- hatch-peer-bob — Exited (137)
- hatch-peer-alice — Exited (137)
- hatch-authd — Exited (137)
- hatch-sentinel — Exited (137)
- hatch-sandbox — Exited (137)
- hatch-egress — Exited (137)
- hatch-runtime — Exited (137)
- hatch-hostsvc — Exited (137)
- hatch-loginagent — Exited (137)
- hatch-postgres — Exited (0)

## 删除
以上 13 个全部 `docker rm`(不带 -v)。

## 保留的卷 (未动, 删前删后 `docker volume ls` 一致)
hatch-os-lab_alice_mail, _alice_share, _authd_secrets, _bob_mail, _bob_share, _home_data, _home_net, _pg_data, _sandbox_skills, _sandbox_ws, _state_data

## 验证
- docker ps -a 无 hatch-os-lab 容器 (0)
- 剩余 9 个均 Up: dockge, uptime-kuma, cadvisor, prometheus, wg-easy, caddy, node-exporter, grafana, homeassistant
- http://localhost:5001 → 200
- 未触碰 homelab 容器/卷、kuma.db、/Volumes/Homelab/data、~/.colima-hatch
- 备注: 未能确认收尾单 task_8KXXEFG4sxNP3goz 的状态(无可见入口); 执行时 VM-B 上无其他进行中的 docker 操作迹象。
