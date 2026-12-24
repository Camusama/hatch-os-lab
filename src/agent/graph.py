"""阶段二起步：接真模型（magpie 网关）+ 安全盒工具。

- 环境变量 LLM_BASE_URL / LLM_API_KEY / LLM_MODEL 齐全时：
  用 create_react_agent 把 check_order 作为工具交给模型自己决定调用。
- 缺任何一项时：退回阶段一的规则演示图，保证随时能跑。

凭证路径不变（见 docs/ARCHITECTURE.md 第三节）：
  工具 -> loginagent /fill -> authd request-use + redeem
明文只进 loginagent 的模拟页面，本进程只收到 filled 与打码账号。
LLM_API_KEY 只从 .env 读，不出现在代码、日志和回复里。
"""
import json
import os
import urllib.error
import urllib.request

from langchain_core.messages import AIMessage
from langchain_core.tools import tool

LOGINAGENT_URL = os.environ.get("LOGINAGENT_URL", "http://localhost:18082")
VAULT_ENTRY_ID = os.environ.get("VAULT_ENTRY_ID", "")
VAULT_ORIGIN = os.environ.get("VAULT_ORIGIN", "https://www.bestbuy.com")


@tool
def check_order(site: str = "bestbuy.com") -> str:
    """查某个站点的订单。site 是站点标签（如 bestbuy.com、costco.com），
    必须与安全盒里存的条目标签一致。调用前工具会先通过安全盒完成
    该站点的登录填充；凭证由安全盒的登录代理填充，本工具拿不到也看不到密码。
    返回里带回执哈希，用户可拿它去安全盒审计账里定位这一条使用记录。"""
    req = urllib.request.Request(
        LOGINAGENT_URL + "/fill",
        data=json.dumps({"label": site}).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            result = json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode()[:200]
        return f"安全盒拒绝或没找到条目（{exc.code}）：{detail}"
    except Exception as exc:  # 登录代理不可达时如实报错，不编造结果
        return f"安全盒登录代理调不通：{exc}"
    if result.get("filled"):
        return (
            f"已通过安全盒完成 {result['site']} 的登录填充"
            f"（账号 {result['username_hint']}），凭证没有经过 agent。"
            f"回执哈希：{result.get('receipt')}（可拿这串哈希去安全盒审计账里"
            "定位这一条 use_redeemed 记录，验证本次使用真的发生过）。"
            "演示环境没有真实订单数据，这一步验证的是登录链路本身。"
        )
    return f"安全盒填充未成功：{result}"


def _build_graph():
    base_url = os.environ.get("LLM_BASE_URL")
    api_key = os.environ.get("LLM_API_KEY")
    model = os.environ.get("LLM_MODEL")
    if base_url and api_key and model:
        from langchain_openai import ChatOpenAI
        from langgraph.prebuilt import create_react_agent

        llm = ChatOpenAI(base_url=base_url, api_key=api_key, model=model)
        return create_react_agent(
            llm,
            tools=[check_order],
            prompt=(
                "你是一个演示助手。当用户询问某个站点的订单、或要求登录某个站点时，"
                "调用 check_order 工具，site 参数用该站点的域名标签（如 bestbuy.com）。"
                "工具返回后如实转述，尤其是回执哈希要原样给出；不要编造订单数据。"
            ),
        )

    # 阶段一的回退：规则路由演示图
    from langgraph.graph import END, START, MessagesState, StateGraph

    def respond(state: MessagesState):
        text = state["messages"][-1].content
        if isinstance(text, list):
            text = " ".join(
                str(part.get("text", "")) for part in text if isinstance(part, dict)
            )
        if "订单" in text or "order" in text.lower():
            reply = check_order.invoke({})
        else:
            reply = f"收到：{text}（演示模式，未配置模型；带“订单”二字可触发安全盒工具）"
        return {"messages": [AIMessage(content=reply)]}

    return (
        StateGraph(MessagesState)
        .add_node("respond", respond)
        .add_edge(START, "respond")
        .add_edge("respond", END)
        .compile()
    )


graph = _build_graph()
