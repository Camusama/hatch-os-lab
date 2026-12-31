"""loop 的开关与上限：用哪套实现、最多几步、模型超时、什么时候压缩历史。

全部可由环境变量覆盖；默认值写死在这里，不跟框架 / SDK 的默认漂移。
"""
import os

from agent.common.env import env_float, env_int


def agent_loop() -> str:
    """omb = 按 OpenMausBot 的 loop 语义重做的实现（loop_omb.py）；
    legacy = 旧实现（create_react_agent 原样）。对照表：docs/loop-omb-mapping.md"""
    return os.environ.get("AGENT_LOOP", "omb").strip().lower()


class LoopSettings:
    @property
    def recursion_limit(self) -> int:          # langgraph superstep 数；一次“模型+工具”约 3 步，按顺序放行的每一批也算一次
        return env_int("AGENT_RECURSION_LIMIT", 150)

    @property
    def wrapup_remaining(self) -> int:         # 剩余步数 ≤ 此值时让模型收尾
        return env_int("AGENT_WRAPUP_REMAINING", 6)

    @property
    def model_timeout_s(self) -> float:        # 单次模型调用超时
        return env_float("LLM_TIMEOUT_S", 120.0)

    @property
    def model_max_retries(self) -> int:
        return env_int("LLM_MAX_RETRIES", 2)

    @property
    def context_window(self) -> int:           # token
        return env_int("AGENT_CONTEXT_WINDOW", 128_000)

    @property
    def compact_at(self) -> float:             # OMB compactBudget 默认 window*0.8；<1 为比例，≥1 为 token 数
        return env_float("AGENT_COMPACT_AT", 0.8)

    keep_exchanges = 2                          # OMB foldPoint keepExchanges=2
    max_summary_bytes = 6000                    # OMB MAX_SUMMARY_BYTES
    model_summary_bytes = 2600                  # OMB: 模型摘要上限
    deterministic_bytes = 3200                  # OMB: 确定性摘要上限
    thrash_ratio = 0.9                          # OMB foldThrashing：折完仍 ≥90% 视为无效
    tool_view_max_chars = 8000                  # 工具结果进模型视图的上限（全文留在 state/详情）



SETTINGS = LoopSettings()


def wrapup_note(remaining_steps) -> str | None:
    """步数临近上限时追加给模型的收尾提示；还早就返回 None。"""
    if not isinstance(remaining_steps, int) or remaining_steps > SETTINGS.wrapup_remaining:
        return None
    return (f"【步数提醒】本轮只剩约 {remaining_steps} 步。不要再开新的工具调用；"
            "用大白话告诉用户已经完成了什么、还剩什么没做、下一步建议，然后结束本轮。")


def tool_error_text(exc: Exception) -> str:
    """工具失败是「结果」，回给模型自己判断，不是整轮崩溃。
    只给一行原因，不带 traceback（原始细节在事件日志里）。"""
    return f"工具执行失败（{type(exc).__name__}）：{str(exc)[:300]}"
