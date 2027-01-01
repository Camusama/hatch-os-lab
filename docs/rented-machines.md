# 几种机器对齐同一套接口

抽象停在公共服务的接口上（主人 2026-12-31 定）：沙箱用 E2B、Sprites，存储用 R2 加 JuiceFS。我们不模拟文件系统，只把几家的接口对齐。

## 接口

约定写在 `integrations/provider.py`，每家都照它实现。E2B 和 Sprites 共用 `integrations/rented.py`（跑命令、技能、断了怎么说），每家只写怎么连、怎么跑一条、怎么放一个文件。

| | E2B | Sprites | HatchOS VM |
|---|---|---|---|
| 代码 | `integrations/e2b/` | `integrations/sprites/` | `integrations/hatchos/` |
| `~` | R2 上的一块盘 | 它自己的盘 | R2 上的一块盘 |
| 看和改文件 | 机器里的小程序 `services/runner/hatch_files.py` | 同左 | 同左 |
| 跑命令 | 机器里的小程序 `services/runner/hatch_run.py`，断线后接着听 | 同左 | 沙箱里的守护进程，先过 sentinel |
| 留底、退回 | `~` 在盘里另存一份 | 平台的检查点，连软件一起 | `~` 在盘里另存一份 |
| 换一台 | 有 | 没有：盘拔不下来 | 整台 VM 可以换 |
| 复制一台 | 没有 | 有，从检查点 | 有，抄一份 `workspace` 和 `skills` |

## Sprites 特有的

- 文件和装过的软件都在它自己的盘上，平台保证睡了醒了都在。机器被整个删掉，文件就没了。
- 命令的账号能用 sudo，所以不往里放任何 R2 凭证。

## 装着整套 HatchOS 的那台

代码在 `integrations/sprites/hatchos.py`。机器是 Sprites，里面的做法是 HatchOS：命令交给机器里的小程序 `services/runner/hatch_ask.py`，由它转给入口，过审批，再进沙箱；发出去之后怎么接着听，和 HatchOS VM 用同一份 `integrations/hatchos/listening.py`。

- 后台只用它，不建、不删、不复制这台机器。
- 审批等级和批准随动作带过去：后台 `policy/handover.py` 写一张单子，机器里的 `hatch_ask.py` 照它改好再放行。等级对不上就不做。
- 只有能断定「没跑起来」的命令才会重发；说不准的只接着听。
- 留底、退回是整台一起，连保险柜和数据库。

## 真机检查

各端同一套用例，同时跑，一两分钟：

```bash
agent-backend/.venv/bin/python tools/machine_check.py
```

退出码和输出、时限、停止、断线接着听、出网、页面和命令互相看得见、技能、睡醒、留底退回、换一台。加一家新的，写好 provider 就能跑。
