"""工具的声明与装配。

    @spec.declare("write", content=lambda path, **_: f"写文件 {path}")
    def write_file(...): ...

arm() 按声明给每个工具套上（由外到内）：任务登记 → 前置检查 → 定死参数 → 审批闸门 → 工具本体。
工具本体不许自己调闸门；没有声明的工具按 external 过闸，不会漏。
"""
import functools
import inspect
import json
from dataclasses import dataclass
from typing import Callable

from agent.nodes import call_order
from agent.policy import approval, gate
from agent.threads import task_tracking


@dataclass(frozen=True)
class Spec:
    # 性质（approval.EFFECTS 之一），或按参数决定性质的函数
    effect: str | Callable[..., str] = "external"
    # 给主人看、也是批文哈希原文的内容；不给就用「工具名 + 参数 JSON」
    content: Callable[..., str] | None = None
    # 注定办不成的先说：返回字符串就直接作为结果，不去问主人
    precheck: Callable[..., str | None] | None = None
    # 过闸之前把某些参数定死：返回要改的参数，或一句不能办的原因。之后送审的和执行的是同一组参数
    pin: Callable[..., dict | str] | None = None
    # (种类, 标题函数, 成功判定)：登记进右侧任务面板，见 task_tracking.tracked
    track: tuple | None = None


SPECS: dict[str, Spec] = {}


def declare(effect, *, content=None, precheck=None, pin=None, track=None, together=False):
    """together：同一次里调好几个时可以一起跑，互不影响。只读的本来就可以，不用写。"""
    def deco(fn):
        if together or effect == "read":
            call_order.may_run_together(fn.__name__)
        SPECS[fn.__name__] = Spec(effect, content, precheck, pin, track)
        return fn
    return deco


def _wrap(name: str, fn, spec: Spec):
    sig = inspect.signature(fn)

    @functools.wraps(fn)
    def gated(*a, **kw):
        bound = sig.bind(*a, **kw)
        bound.apply_defaults()
        args = dict(bound.arguments)
        for p in sig.parameters.values():
            if p.kind is p.VAR_KEYWORD:
                args.update(args.pop(p.name, {}))
        if spec.precheck:
            early = spec.precheck(**args)
            if early:
                return early
        if spec.pin:
            pinned = spec.pin(**args)
            if isinstance(pinned, str):
                return pinned
            args.update(pinned)
            a, kw = (), args
        effect = spec.effect(**args) if callable(spec.effect) else spec.effect
        content = (spec.content(**args) if spec.content else
                   f"{name} " + json.dumps(args, ensure_ascii=False, sort_keys=True, default=str))
        return gate.exec_gate(name, content, effect) or fn(*a, **kw)

    if spec.track:
        return task_tracking.tracked(*spec.track)(gated)
    return gated


def arm(tools: list) -> list:
    """就地套上闸门并返回同一个列表。重复调用不会套两层。"""
    for t in tools:
        if not getattr(t.func, "_armed", False):
            t.func = _wrap(t.name, t.func, SPECS.get(t.name, Spec()))
            t.func._armed = True
    return tools


def undeclared(tools: list) -> list[str]:
    return [t.name for t in tools
            if t.name not in SPECS or not (callable(SPECS[t.name].effect)
                                           or SPECS[t.name].effect in approval.EFFECTS)]
