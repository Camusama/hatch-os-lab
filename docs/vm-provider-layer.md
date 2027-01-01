# 三种机器，一套接口

命令可以在三个地方跑：E2B、HatchOS VM、Sprites。Agent 只认一套接口，不知道背后是容器还是云上的机器。

```
agent/tools/sandbox.py        助手要跑命令
  → agent/compute/computes.py   这条对话选的是哪一端
  → agent/compute/vmops.py      授权 → 写审计（vm_audit）→ 才放行；查不到或记不下就不执行
  → agent/compute/providers.py  端名 → 那一家的实现（只有这个文件认识各家）
  → integrations/               e2b/vm.py、hatchos/vm.py、sprites/vm.py，都照 provider.py 实现
```

`integrations/` 不引用 `agent/` 的任何代码，`agent-backend/tests/layers_tests.py` 守着这条。

## 接口

全部方法和约定写在 [`integrations/provider.py`](../agent-backend/src/integrations/provider.py)。三条要点：

- 机器名、复制出来的句柄、检查点编号都不解释，只存、只传回去；格式由各家自己认。
- `exec` 到时限必须真停掉命令，两路输出分开给。
- 差别用方法说明，不判断名字：`files_apart`（文件在 R2，机器没了还在）、`local_resources`（占本机内存，受数量上限约束）。

## 各家怎么接

| | E2B | Sprites | HatchOS VM |
|---|---|---|---|
| 怎么调 | 官方 Python SDK | 官方 HTTP 接口 | edge → sentinel → 沙箱守护进程；开停用 docker compose |
| 文件 | 整个 `~` 是 R2 上的一块盘 | 它自己的盘 | 整个 `~` 是 R2 上的一块盘，由旁边的 `hatch-home` 容器挂好 |
| 睡与醒 | 闲两分钟停，下一条命令叫醒 | 平台自己管 | 后台值守管（`cells.py`、`machine.py`） |
| 装的软件 | 装在 `~` 里的留得住，apt 装的跟机器走 | 在它自己的盘上，和文件一起留底 | 从软件清单重装 |
| 复制一台 | 不支持 | 平台的检查点 | 照 compose 定义另起一个容器 |

E2B 和 Sprites 共用 `rented.py`：跑命令、断线接着听、技能。命令再过一次 sentinel 是 HatchOS VM 自己多的一道，云端不经过它，所以授权和审计放在前面的 `vmops.py`。

## 加一家新的

1. 在 `integrations/` 下建一个文件夹，实现 `provider.py`；租来的机器继承 `RentedVM`，只写怎么连、怎么跑一条、怎么放一个文件。
2. 在 `agent/compute/providers.py` 登记端名。
3. 跑真机检查 `tools/machine_check.py`，三种机器同一套用例（见 [compute-switch.md](compute-switch.md)）。

HatchOS VM 也可以装在远端 VPS 上：`VM_BACKEND=vps`，见 [vps-deploy.md](vps-deploy.md)。
