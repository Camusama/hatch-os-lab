# 可插拔引擎（2026-12-27）

主对话的 agent 循环藏在 `Engine` 接口后面（`agent-backend/src/agent/nodes/engines.py`）：

| 成员 | 含义 |
|---|---|
| `name` / `label` | 标识与说明 |
| `capabilities` | 能力声明（streaming、tool_calling、interrupt_resume、shared_exec_gate、deny_fallback、native_subagents、context_compaction、step_cap_wrapup…） |
| `build(llm, tools, prompt)` | 返回可 invoke / stream 的 LangGraph 图，工具已绑定 |

## 两个实现

- `langgraph`（默认）：包装 `loop_omb.build_agent`（压缩 + 步数上限 + 事件采集）；`AGENT_LOOP!=omb` 时退回 `create_react_agent`。
- `toolcall`：手写 StateGraph，两个节点 `model` / `tool`。`llm.bind_tools` 的 OpenAI 兼容 tool-calling；每个工具调用用 `Send` 分发，中断续跑时不重跑已完成的调用；`GraphBubbleUp`（审批中断）原样上抛，其他异常转成“工具执行失败”文本；临近步数上限用不绑工具的模型收尾。没有上下文压缩。

两者的工具在装配时都套上 `policy/gate.py` 的同一道闸门，所以审批分级、拒收回落对两个引擎完全一致（验收时两个引擎都跑了 sealed 拒收）。

## 切换

`AGENT_ENGINE=langgraph|toolcall`，**进程启动时读**，图在 import 时构建：

```bash
cd agent-backend
AGENT_ENGINE=toolcall bash cluster/run-cluster.sh stop
AGENT_ENGINE=toolcall bash cluster/run-cluster.sh start   # 约 1 分钟，期间 /hub/* 502
```

未知值回落 langgraph，并在状态里带 `fallback_reason`。当前引擎可见：设置页“引擎与协调器节奏”卡、`GET /hub/engine`、`tool_gated` 事件的 `engine` 字段。

## 没做的

- Claude Code / Codex / Grok / Copilot 这类 CLI 原生引擎及其原生子 agent 继承。
- 运行时热切换（需重启副本）；已在跑的 run 不会换引擎。
- `VM_BACKEND=local|sprites` 是算力层，不在本项范围。
- 模型对“你是什么引擎”的自述不可信（它只知道自己的模型名），验收以状态 API/设置页为准。
