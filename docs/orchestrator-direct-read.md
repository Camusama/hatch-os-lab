# VM 不启动时：编排层直读家目录（skill / memory 加载）与无 VM 模式

> 2026-12-31 补：下文讲的自制文件服务（Ganesha、活盘 livedisk、本地卷）都已去掉，文件现在怎么存见 [storage-layer.md](storage-layer.md)。留作研究记录。

> 2026-12-30 补：`read_home_file` / `write_home_file` 已换成 `read_file` / `write_file` / `edit_file` / `list_files` / `delete_file`，下文的旧名字是当时的记录。写入立刻落盘，只有存文件的盘没挂上时才排队。

> 这一块的关键判断：**「读家目录」和「启动 VM」是两件独立的事。**
> 家目录住在存储服务上、编排层住在 VM 外面，VM 只是执行端，不是存储的
> 看门人。所以 VM 关着的时候，编排层照样能读 memory、加载 skill、
> 回答简单问题；只有任务真的需要「在用户环境里执行」时，才把 VM 拉起来。

## 读和执行是两种权限

| 动作 | 需要什么 | VM 要启动吗 |
|---|---|---|
| 读 memory、读文件、加载指令型 skill | 存储服务的读接口 | 不要 |
| 回答不依赖工具的简单问题 | 模型 + 上下文（可含直读到的文件） | 不要 |
| 跑脚本、改文件、产生副作用 | 一个执行环境 | 要（用户 VM，或编排层旁的轻量沙箱） |

把这两件事拆开，VM 就从「用户的家」降格成「随用随开的执行端」：
长期不活跃就关掉/回收它，不丢任何东西——状态在 PG 的账本里、
家目录在文件服务里、凭据在 authd 里。

## skill 的两种形态，加载方式完全不同

- **指令型 skill**（SKILL.md：一份写给模型看的说明书 + 元数据）：
  「加载」= 编排层把文件读出来、内容放进上下文，仅此而已。
  没有执行，就不需要执行环境，VM 关着照样加载。
- **执行型 skill**（脚本、程序）：定义文件照样可直读，但真要「跑」
  才需要执行环境——这时才轮到 VM 或沙箱。

memory 是同一道理：记忆就是家目录里的文件，编排层直读。
（Muse 本体就是活样本：它读用户的 MEMORY.md、加载技能，
从来不需要先启动用户的 VM。）

## 无 VM 模式的流程

用户回来问了个简单问题，而 VM 是关着的：

1. 编排层接住请求，按需直读存储（memory、相关 skill 定义、文件）；
2. 模型直接回答，这一轮不碰任何执行类工具，VM 一直关着；
3. 家目录毫发无损：它在文件服务里原封不动，最多被只读地看几眼；
4. 若任务升级到需要执行，再懒启动 VM（代价是冷启动的等待），
   VM 开机把家目录挂回去，接着干。

## OpenMausBot 里的对应代码（可直接参考）

它的形状不同（本地优先、单机 harness），但这一块的实现是现成的：

- `server/lent-copies.ts` + `docs/files.md`（"Lent folders while the
  computer is away"）：用户的电脑离线时，`shared_computer` 的文件夹
  读请求由**服务端保存的副本**直接回答，不报错；写请求不落盘，
  先 **staged 暂存**，等电脑回来再按冲突规则应用回去——「电脑是
  权威，服务端副本只读应急」。这正是无 VM 模式的完整产品版，
  连「写怎么办」都给了答案：暂存待办，不假装写成功。
- `docs/bot-box.md`：bot 的记忆和技能住在服务端数据根的
  `workspaces/<bot>` 里，由 harness 持有；每轮执行时才把本轮的
  工作文件夹和该 bot 的文件夹 bind 进沙箱。**文件的所有权在
  编排侧，执行端只是被喂到什么用什么**——读不需要经过执行端。
- 数据根布局（`~/.openmausbot`：`messages.db`、`config.json`、
  每 bot 一个文件夹）说明同一件事：状态组织在编排层手里，
  电脑/沙箱是可替换的消耗品。

与原图对照：原图把这件事拆得更开——存储是独立服务、编排在 VM 外、
VM 里只有 cell，所以「直读」是结构上自然的结果；OpenMausBot 是
同一哲学在单机上的折叠版。

## 本项目的实现（2026-12-25 实测）

文件服务 `hatch-fileserver` 有两张脸：

- **NFS 导出**（M8）：给 VM 挂载的脸，VM 把家目录当本地盘；
- **只读 HTTP API**（`services/fileserver/own_disk/homeapi.py`，宿主机
  127.0.0.1:18083，token 鉴权，只读、路径不得越出家目录）：
  给编排层的脸。

主 agent（agent-backend）的只读工具：

- `list_home_skills()`：扫 `skills/*/SKILL.md`，给出名字和一句话用途（2026-12-28 加）。
  每次现读、不缓存；只有脚本没有说明书的不列。顺序是先看这份清单、对上号、
  再读说明书，某一步真要跑程序才叫醒 VM；
- `load_skill(name)`：读 `skills/<name>/SKILL.md` 进上下文（指令型）；
- `fetch_url(url)`：后端进程自己发 HTTPS GET，把文本 / JSON 原样拿回来（2026-12-28 加，
  `integrations/fetch.py`）。不经过文件服务，也不经过 VM。后端跑在宿主机上，够得着局域网和
  本机服务，所以按沙箱出口门的规矩来：域名白名单（`FETCH_ALLOW`）、只连公网 IP、
  不跟跳转、不带凭证、有大小和时间上限；审批等级照样管它；
- `read_home_file(path)`：直读家目录任意文件（如 `memory/notes.md`）。

实测：停掉 runtime cell（VM 关机）后，经真实聊天链路提问——
agent 用 load_skill 加载了 weather-brief 技能并严格按其格式作答
（首行「天气简报：」、尾行固定句），又用 read_home_file 读出备忘里
的演练暗号词。整个过程 VM 没有启动。执行型路径（Sandbox）不受
影响，需要跑东西时仍走它或拉起 VM。

## 附：NFS / WebDAV 这类服务的连接是 user level 的吗

是。**服务进程是共享的，连接是按用户隔离的**，隔离点有四个，
缺一不可：

1. **导出/共享本身**：每个用户一块自己的导出（自己的根目录），
   别人连不进来、也看不见；
2. **凭据**：WebDAV/SMB 是每人一个账号口令；NFS 靠导出表限定
   客户端 + 强制身份（见下）；
3. **根目录**：挂载点在客户端长得都一样（/home），但背后指向的
   是各自的那块存储；
4. **身份强制**：服务端把连接映射到该用户的 POSIX uid/gid，
   文件权限按这个身份执行，用户冒充不了别人。

把这四点做成产品的就是 **AWS EFS 的 Access Point**：同一个文件
系统，不同 access point = 不同根目录 + 不同强制身份，连接参数
随用户而变。我们 fileserver 的 ganesha 导出表就是这本账的教学版：
一个用户一个 EXPORT 块（Path/Pseudo/身份），要加用户就加一块，
服务进程还是那一个。

## 附：真实 JSON 实例（2026-12-25 实测抓取）

**写暂存的两条真实记录**（文件服务 /export/.staged/ 里的原文；
第一条已落盘，第二条因 expected_sha256 与现文件不符被标
conflict、原文件未被覆盖）：

```json
{"id": "1798257199414-b55236", "path": "notes/staged-demo.txt",
 "content": "VM 关着时暂存的一行字。", "expected_sha256": null,
 "staged_at": 1798257199.41, "status": "applied", "applied_at": 1798257199.69}
{"id": "1798257238918-5c046e", "path": "notes/staged-demo.txt",
 "content": "想覆盖", "expected_sha256": "0000wrong",
 "staged_at": 1798257238.91, "status": "conflict"}
```

**直读家目录的真实返回**（read_home_file 读 memory/notes.md）：

```text
# 备忘

演练暗号词是：蓝色月亮。
```
