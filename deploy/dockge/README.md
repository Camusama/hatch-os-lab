# :5002 的 Dockge

官方 Dockge 1.5.0 加一个小补丁（`honest_status.py` 开头写了改哪里、为什么），跑在 `~/.colima-hatch` 那台虚拟机里。

**VM 睡着时**：5002 由常开的平台层守着。打开网页会叫醒计算 VM，等十几秒自动进入；忘关的旧标签页不会叫醒它，也不拦着它休眠。见 `docs/platform-layer.md`。

**分工**：部署只在仓库里用 `docker compose` 做；Dockge 只用来看状态、日志、终端和启停。在 Dockge 里点「部署」「更新」「下线」「删除」会报缺口令并停下，这是有意的。

**哪些服务不在这里**：这里管的是计算 VM。文件服务是 Mac 上的一个进程，页面上单列成「fileserver（在 Mac 上，不在 VM 里）」，状态是探它的端口得来的；日志在 `~/.hatch-platform/files.log`，停了平台层会自动拉起来。

**改了仓库的 `docker-compose.yml` 或 `docker-compose.override.yml`**：部署完跑一次 `deploy/dockge/sync.sh`。只想看一不一致，加 `--check`。

**改了这个目录**：

```bash
export DOCKER_HOST=unix://$HOME/.colima-hatch/default/docker.sock
docker compose -f deploy/dockge/compose.yaml up -d --build
```

回退：`git revert` 对应提交，再跑上面这句。账号和设置在虚拟机数据盘的 `/mnt/lima-colima/dockge-hatch/data`，重建容器、换一台新虚拟机都不影响。
