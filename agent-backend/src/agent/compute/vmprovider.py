"""VM provider 层：三层架构的最底层，唯一允许碰 VM 细节的地方。

三层（只经接口调用，不许跨层直连内部实现；tests/layers_tests.py 守着）：

  Agent loop 层   LangGraph 图与工具：决定「要做什么」，经 runtime 层办事，
                  不知道 cell 是容器还是云上的机器。
  runtime 层      vmops.py（授权 + 审计，每次动 VM 必经）、forks.py（登记与上限）、
                  cells.py（睡与醒）。只调本模块的接口，
                  代码里不出现 docker / compose / fly 字样。
  provider 层     本模块：真正消费 VM 的一层，可插拔、按 VM_BACKEND 选——
                  VM_BACKEND=local   自研 provider：Colima 容器 + compose +
                                     sandbox 守护进程（经 edge/sentinel 调用），
                                     检查点是 /workspace + /skills 的 tar 快照。
                  VM_BACKEND=vps     同一套自研实现，机器换成远端 VPS
                                     （docs/vps-deploy.md）：docker 与各端点
                                     经 SSH 隧道，compose 定义叠 VPS 那层。
                  VM_BACKEND=sprites Fly.io Sprites provider：经官方 HTTP 接口用
                                     云端整机（整机文件检查点、fork、
                                     闲置停转与按需唤醒都是平台原生能力）。

按对话选端（computes.py）时另有三个去处，与 VM_BACKEND 无关：host 是本地电脑（vm_connector.py，经用户 Mac 上的连接器），
cloud 是 Sprites 那台主机器，microvm 是 E2B 的微型虚拟机（vm_microvm.py，文件在 R2）。compute_target() 把端名翻成 (provider, cell)。

provider 内部细节（接口路径、docker 参数、compose 服务名、检查点编号
格式、Sprites 的 v1/v2 版本号）不得漏到接口以上：runtime 只拿不透明的
cell 名与检查点 id，格式由各 provider 自己解释。

接口契约（方法集 = runtime 层今天真实用到的动作，不多不少）：
- start/stop(cell) -> str | None     None = 成功，字符串 = 失败原因
                                     （原因直接给人看）
- probe(cell) -> dict                没有 "error" 键 = 已就绪
- create(cell) -> dict               机器不存在就建出来并启动；已存在则
                                     返回现状。返回 {name, status, ...}
- destroy(cell) -> str | None        幂等：本来就不存在也算成功
- exec(cell, cmd, session, timeout) -> {"exit", "output", "stdout", "stderr",
                                      "truncated", "timed_out", "ms", ...}
                                     stdout / stderr 分开给，output 是两路
                                     合在一起的（早先的契约，保留）；truncated
                                     = 截断过，timed_out = 到时限被停掉。
                                     timeout 默认 15 秒，最长 120。session 是
                                     可选会话标识：本地 provider 有持久
                                     shell；Sprites 的 exec 是无状态的，
                                     不保证 cwd/环境跨调用保留（命令须
                                     自包含），这是接口明示的差异。
- write_file / read_file(cell, path, bytes)
                                     经各 provider 自己的 exec 通道分块
                                     base64 进出（本地守护进程有 8000 字
                                     输出截断，分块绕开；Sprites 同理）。
- checkpoint(cell, name) -> meta     meta["id"] 是不透明 id
- list_checkpoints(cell) -> [meta]
- restore(cell, id) -> {"restored": id, "files": int | None}
- skills / save_skill / run_skill(cell, …)  脚本型技能
- fork_handle(fork_id) -> 句柄；fork(cell, 句柄, from_checkpoint)；destroy_fork(句柄)
                                     机器级克隆。句柄不透明，可以当 cell 传给
                                     exec / probe；登记与路由在 agent/compute/forks.py。
- missing() -> str                   没配好的原因，空 = 可以用（给「选算力端」用）
- 能力差异用属性表达（local_resources 等），上层不看后端叫什么名字。

令牌与凭据：Sprites 的访问令牌只由 sprites_client.py 从环境变量 SPRITES_TOKEN 读，
不落日志；没有就算没配置，不会去借本机 fly 的登录态。VM_BACKEND 只从环境读，默认 local。
"""
import os
import time

from agent.compute.vm_base import VMProvider
from agent.compute.vm_connector import ConnectorProvider
from agent.compute.vm_local import LocalProvider, VpsProvider
from agent.compute.vm_microvm import MicrovmProvider
from agent.compute.vm_sprites import SpritesProvider

_local: LocalProvider | None = None
_sprites: SpritesProvider | None = None
_selected: VMProvider | None = None
_host = ConnectorProvider()
_microvm: MicrovmProvider | None = None
CLOUD = ("cloud", "microvm")   # 外部服务上的两端：都要走网络去问，各有一台主机器
_checked: dict[str, tuple[float, str]] = {}   # 端 → (什么时候查的, 不能用的原因)
CLOUD_CHECK_S = 300        # 能用时多久再问一次
CLOUD_RETRY_S = 20         # 不能用时多久再问一次
_seen: dict[str, tuple[float, str]] = {}      # 端 → (什么时候看的, 主机器的状态)
CLOUD_LOOK_S = 3


def _backend() -> str:
    b = os.environ.get("VM_BACKEND", "local").strip().lower()
    if b not in ("local", "vps", "sprites"):
        raise RuntimeError(f"不认识的 VM_BACKEND={b}（local / vps / sprites）")
    return b


def local_provider() -> LocalProvider:
    """自研栈的 provider 单例：本机那套，或 VM_BACKEND=vps 时远端那套。"""
    global _local
    if _local is None:
        _local = VpsProvider() if _backend() == "vps" else LocalProvider()
    return _local


def sprites_provider() -> SpritesProvider:
    """Sprites provider 单例。与 VM_BACKEND 无关地可取：backend 切回
    local 后，存量 sprites fork 的 exec/销毁仍要按登记找到它。"""
    global _sprites
    if _sprites is None:
        _sprites = SpritesProvider()
    return _sprites


def get_provider() -> VMProvider:
    """按 VM_BACKEND 选 provider（默认 local）。进程级单例。"""
    global _selected
    if _selected is None:
        _selected = sprites_provider() if _backend() == "sprites" else local_provider()
    return _selected


def provider_for(cell: str) -> VMProvider:
    """这个 cell 归哪个 provider 管：选中的 provider 不管的（如 Sprites
    模式下的 peer cell）落回本地 provider。"""
    p = get_provider()
    return p if p.manages(cell) else local_provider()


def by_handle(handle: str) -> VMProvider:
    """fork 句柄 → 建它的那个 provider。后端切换之后，存量的 fork 仍找得到主人。"""
    return local_provider() if LocalProvider.owns_handle(LocalProvider, handle) else sprites_provider()


def cloud_provider(compute: str) -> VMProvider:
    """外部服务上那一端的 provider。"""
    global _microvm
    if compute == "cloud":
        return sprites_provider()
    if _microvm is None:
        _microvm = MicrovmProvider()
    return _microvm


def compute_target(compute: str) -> tuple[VMProvider, str]:
    """算力端（computes.py 的 host / cloud / microvm）→ (provider, 该 provider 认得的 cell)。没配好就抛异常，绝不落到别的端。"""
    if compute not in ("host", *CLOUD):
        raise RuntimeError(f"没有执行：没有 {compute} 这一端")
    why = missing(compute)
    if why:
        raise RuntimeError(f"没有执行：{why}")
    return (_host, "host") if compute == "host" else (cloud_provider(compute), "sandbox")


def missing(compute: str) -> str:
    """这个端没配好的原因，空 = 可以选。外部服务要走网络，结果记几分钟。"""
    if compute not in CLOUD:
        return _host.missing() if compute == "host" else ""
    at, why = _checked.get(compute, (0.0, ""))
    if not at or time.monotonic() - at > (CLOUD_RETRY_S if why else CLOUD_CHECK_S):
        why = cloud_provider(compute).missing()
        _checked[compute] = (time.monotonic(), why)
    return why


def host_refusal(cmd: str, timeout: int) -> str:
    """本地电脑现在跑不了这条命令的原因，空 = 可以去问用户了。"""
    return _host.refusal(cmd, timeout)


def cloud_state(compute: str, max_age_s: float = CLOUD_LOOK_S) -> str:
    """那一端的主机器：running / sleeping / absent / unknown。只看，不会叫醒它；面板每秒都来问，记几秒。
    max_age_s：最多用多久以前看到的，0 = 现在就去看。"""
    at, state = _seen.get(compute, (0.0, ""))
    asked = time.monotonic()
    if not at or asked - at >= min(max_age_s, CLOUD_LOOK_S):
        state = cloud_provider(compute).state("sandbox")
        _seen[compute] = (asked, state)   # 记发问的时刻：问的途中变了，不算新的
    return state


def cloud_name() -> str:
    """Sprites 主机器的名字，命令里 hostname 答的就是它。"""
    return sprites_provider().resolve("sandbox")


def cloud_start(compute: str) -> str | None:
    return cloud_provider(compute).start("sandbox")


def cloud_sleep(compute: str) -> str | None:
    return cloud_provider(compute).stop("sandbox")


def release_files(area: str) -> None:
    """这处文件要整个换成另一版：挂着它的那台机器先放开。"""
    provider = cloud_provider("microvm")
    if provider.files_area("sandbox") == area:
        provider.release_files("sandbox")


def machine_of(env: str) -> tuple[VMProvider, str]:
    """能留底、复制、存技能的那台机器：main 是 HatchOS VM，cloud / microvm 是那一端的主机器。"""
    return compute_target(env) if env in CLOUD else (get_provider(), "sandbox")


def compute_of_handle(handle: str) -> str:
    """复制出来的这台归哪一端：sandbox / cloud。"""
    return "sandbox" if by_handle(handle) is get_provider() else "cloud"
