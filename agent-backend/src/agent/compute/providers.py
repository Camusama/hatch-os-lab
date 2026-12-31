"""三端各由谁来办：把端名、复制出来的句柄翻成 integrations 里的那一份实现。

  sandbox  HatchOS VM   integrations/hatchos（VM_BACKEND=vps 时是远端那套，docs/vps-deploy.md）
  microvm  E2B          integrations/e2b
  cloud    Sprites      integrations/sprites

只有这个文件认识各家的实现。要动机器的一律走 vmops.py（授权 + 审计），不直接来这里拿。
"""
import functools
import os
import time

from integrations.e2b.vm import E2BVM
from integrations.hatchos.vm import HatchOSVM
from integrations.hatchos.vps import VpsVM
from integrations.provider import VMProvider
from integrations.sprites.vm import SpritesVM

CLOUD = ("cloud", "microvm")   # 外部服务上的两端：都要走网络去问，各有一台主机器
CLOUD_CHECK_S = 300        # 能用时多久再问一次
CLOUD_RETRY_S = 20         # 不能用时多久再问一次
CLOUD_LOOK_S = 3
_checked: dict[str, tuple[float, str]] = {}   # 端 → (什么时候查的, 不能用的原因)
_seen: dict[str, tuple[float, str]] = {}      # 端 → (什么时候看的, 主机器的状态)


@functools.cache
def hatchos() -> VMProvider:
    """HatchOS VM 这一端，也管着它旁边的同伴等容器。"""
    backend = os.environ.get("VM_BACKEND", "local").strip().lower()
    if backend not in ("local", "vps"):
        raise RuntimeError(f"不认识的 VM_BACKEND={backend}（local / vps）")
    return VpsVM() if backend == "vps" else HatchOSVM()


@functools.cache
def sprites() -> SpritesVM:
    return SpritesVM()


@functools.cache
def e2b() -> E2BVM:
    return E2BVM()


def cloud(compute: str) -> VMProvider:
    """外部服务上那一端，不管配没配好。"""
    return sprites() if compute == "cloud" else e2b()


def by_handle(handle: str) -> VMProvider:
    """复制出来的那台归谁管。"""
    return sprites() if sprites().owns_handle(handle) else hatchos()


def compute_of_handle(handle: str) -> str:
    """复制出来的那台归哪一端：sandbox / cloud。"""
    return "cloud" if sprites().owns_handle(handle) else "sandbox"


def machine_of(env: str) -> tuple[VMProvider, str]:
    """能留底、复制、存技能的那台机器：main 是 HatchOS VM，cloud / microvm 是那一端的主机器。
    没配好就抛异常，绝不落到别的端。"""
    if env == "main":
        return hatchos(), "sandbox"
    if env not in CLOUD:
        raise RuntimeError(f"没有执行：没有 {env} 这一端")
    why = missing(env)
    if why:
        raise RuntimeError(f"没有执行：{why}")
    return cloud(env), "sandbox"


def missing(compute: str) -> str:
    """这个端没配好的原因，空 = 可以选。外部服务要走网络，结果记几分钟。"""
    if compute not in CLOUD:
        return ""
    at, why = _checked.get(compute, (0.0, ""))
    if not at or time.monotonic() - at > (CLOUD_RETRY_S if why else CLOUD_CHECK_S):
        why = cloud(compute).missing()
        _checked[compute] = (time.monotonic(), why)
    return why


def cloud_state(compute: str, max_age_s: float = CLOUD_LOOK_S) -> str:
    """那一端的主机器：running / sleeping / absent / unknown。只看，不会叫醒它；面板每秒都来问，记几秒。
    max_age_s：最多用多久以前看到的，0 = 现在就去看。"""
    at, state = _seen.get(compute, (0.0, ""))
    asked = time.monotonic()
    if not at or asked - at >= min(max_age_s, CLOUD_LOOK_S):
        state = cloud(compute).state("sandbox")
        _seen[compute] = (asked, state)   # 记发问的时刻：问的途中变了，不算新的
    return state


def cloud_name() -> str:
    """Sprites 主机器的名字，命令里 hostname 答的就是它。"""
    return sprites().resolve("sandbox")


def release_files(area: str) -> None:
    """这处文件要整个换成另一版：挂着它的那台机器先放开。"""
    if area in CLOUD:
        cloud(area).release_files("sandbox")
