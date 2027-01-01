# E2B：机器随用随换，整个 ~ 都留着

平时跑命令的那一端，新对话默认用它。机器是消耗品，`~` 才是要紧的：停了几个小时，就换一台全新的，接上同一个 `~`，登录和装好的工具照样能用。

思路来源：[豆包工作的存算分离](https://developer.volcengine.com/articles/7717867918767177764)；做法参考 `tanstack-sandbox-lab`。存储这一半见 [storage-layer.md](storage-layer.md)。

## 在哪

| 部分 | 在哪 |
|---|---|
| 机器的开、停、换、跑命令 | `agent-backend/src/integrations/e2b/vm.py` |
| `~` 什么时候挂、归谁 | `agent-backend/src/integrations/home_disk.py` |
| 机器里的挂盘程序 | `services/homedisk/home_disk.py`，每次准备机器时写进去 |
| 模板（装好了 JuiceFS 和常用工具，没有密钥） | `services/microvm/build_template.py`，改了才要重建 |

## 规矩

- 闲两分钟停机。停得不久就叫醒原来那台；停久了直接换新的。面板上也能点「换一台」。
- `/workspace` 就是 `~/workspace`，`/skills` 就是 `~/skills`。
- `~` 里有 `startup.sh` 的话，每台新机器会自动跑它，日志在 `~/startup.log`。
- 命令的账号没有管理员权限，读不到临时凭证。
- 出网和另外两端同一份白名单，再加 R2。由平台在机器外面执行。

## 做不到的

- 用 apt 装到系统里的，换了机器就没了。装在 `~` 里的留得住。
- 不能复制出另一台：那块盘同时只能挂在一台机器上。
- 开着的程序不会跟着换过去。

## 装和换

1. `agent-backend/.env` 填 `E2B_API_KEY`，重启副本。没填就标「未配置」，不能选。
2. 换 E2B 账号，或改了模板：`cd agent-backend && .venv/bin/python ../services/microvm/build_template.py`。

`e2b` 这个包会把 `opentelemetry-api` 带到和 LangGraph 不合的版本，所以 `pyproject.toml` 里钉在 1.46 以下。

## 测试

离线：`microvm_tests.py`（机器）、`home_disk_tests.py`（盘归谁）。改了挂载或 provider，必须跑真机检查 `tools/machine_check.py microvm`，再在 :3080 走一遍电池 B28。
