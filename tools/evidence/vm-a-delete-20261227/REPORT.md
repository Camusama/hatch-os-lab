# VM-A (~/.colima) 删除报告 — 2026-12-27
用户 14:02 已批准删除 VM-A 及其中 12 个已停 hatch 回滚容器。

## 删前
- VM-A: default Stopped (2 CPU/2GiB/100GiB 标称)；du -sh ~/.colima = 23G
- 基线: /Volumes/Homelab/colima Running (4C/3GiB/200GiB)；~/.colima-hatch Running (2C/4GiB/30GiB)
- 根盘: 12Gi 已用, 213Gi 可用

## 删除
1. `COLIMA_HOME=~/.colima colima delete -f`（-f 仅为跳过交互确认）：输出 "Deleted colima ... done"，rc=0；有一条 "Failed to unlock disk" 警告（实例已停，无害）。
2. 该命令默认保留持久数据盘 _lima/_disks/colima/datadisk（稀疏文件，实占约 22G，12 个回滚容器的数据在其中），~/.colima 仍占 22G。为兑现"连容器一起清"，随后对该精确路径执行 `rm -rf ~/.colima`（用户批准范围内）。
3. 结果: ~/.colima 不存在；根盘可用 213Gi -> 236Gi（回收约 23G）。

## 删后验证（只读）
- kuma :3009 -> 302 (期望 302)
- HomeAssistant :8123 -> 200 (期望 200)
- hatch edge :18088/health -> 200 (期望 200)
- 默认 context homelab docker ps: 8 个容器（uptime-kuma, cadvisor, prometheus, wg-easy, caddy, node-exporter, grafana, homeassistant），均 Up
- colima list: /Volumes/Homelab/colima 与 ~/.colima-hatch 各一台 Running；~/.colima 无实例

## 未触碰
另两台 VM 的容器/文件、/Volumes/Homelab/data、kuma.db、livedisk/、公司电脑。
