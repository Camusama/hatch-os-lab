"""和同伴助手（bob / alice）打交道的工具：问问题、让它对外发消息。"""
import re

from langchain_core.tools import tool

from agent.clients import edge_client
from agent.compute import cells
from agent.policy import approval_cards
from agent.policy import approval
from agent.tools import spec


@tool
@spec.declare("external", together=True, content=lambda question, peer, **_: f"ask_peer {peer}：{question}",
              track=("peer", lambda question="", peer="bob", **_: f"问 {peer}：{question}"[:200],
                     lambda out: not re.match(r"问 \S+ 出错|cell 唤醒", out)))
def ask_peer(question: str, peer: str = "bob") -> str:
    """问某个 peer（peer cell 里的 agent，如 bob 或 alice）一个问题。
    peer 们各在自己隔离的 cell 里，用推理也要经 sentinel 放行；
    问答走 Peer Transport 加密通道（握手+准入票+密文帧）。"""
    asleep = cells.ensure_awake(f"peer-{peer}")
    if asleep:
        return asleep
    r = edge_client.request(f"/ask-{peer}", {"text": question}, main_agent=True)
    reply = r.get(f"{peer}_reply")
    if not reply:
        return f"问 {peer} 出错：{r}"
    cells.touch(f"peer-{peer}")
    return reply


@tool
@spec.declare("external", content=lambda content, **_: content,
              track=("peer", lambda content="", peer="bob", to="user", **_: f"让 {peer} 发给 {to}：{content}"[:200],
                     lambda out: out.startswith(("审查通过，已发送并投递", "用户已批准，已发送并投递"))))
def message_peer(content: str, peer: str = "bob", to: str = "user") -> str:
    """让某个 peer 对外发送一条消息。peer 可选 bob / alice；
    to 是收件方：user（主人，默认）或另一个 peer 的名字。
    注意 scope：alice 只能发给 user，bob 可以发给 user 和 alice。
    流程对照 Muse Network 的审批链：
    peer 先 propose，reviewer 审查，通过就凭内容哈希发送投递；
    被扣下时本工具会中断（interrupt），把审批卡弹给用户，
    用户批准后经主 agent 通道登记批准再发送，拒绝则永不发送。
    注意：被恢复时本工具会从头重跑，propose 是幂等的（同一内容同一哈希，
    未批准的提议不会被登记），所以重跑安全。"""
    # 收件方是另一个 peer 时，投递会打到它的 cell，也得醒着
    for name in (peer,) if to == "user" else (peer, to):
        asleep = cells.ensure_awake(f"peer-{name}")
        if asleep:
            return asleep
    prop = edge_client.request(f"/propose-{peer}", {"payload": content, "to": to}, main_agent=True,
                               timeout=PEER_TIMEOUT_S)
    if "error" in prop:
        return f"提议失败：{prop}"
    if prop.get("decision") == "approved":
        return _send(peer, to, content, prop["hash"], passed="审查通过")
    if not _owner_approves(peer, to, content, prop):
        _register_decision(content, to, prop["hash"], "reject")
        return "用户拒绝了这条消息，未发送（拒绝决定已记入 sentinel 审计）。"
    registered = _register_decision(content, to, prop["hash"], "approve")
    if not registered.get("registered"):
        return f"批准登记失败：{registered}"
    return _send(peer, to, content, prop["hash"], passed="用户已批准")


def _owner_approves(peer: str, to: str, content: str, prop: dict) -> bool:
    """审查扣下了：弹卡问主人。第一次走到这里会中断整个 run，主人点了之后从头重跑。

    重跑时 interrupt 按「第几次停」给答案，而 ask 档下闸门那张卡批过就不再停，
    这里先拿到的会是闸门那张的答案。所以逐个认：批的不是这张卡就看下一个，没有了自然弹出这张卡；
    只要是拒绝，不管是哪张卡的，都停。"""
    from langgraph.types import interrupt
    code = _card_code(peer, to, prop["hash"])
    while True:
        answer = interrupt({"type": "approval_request", "peer": peer, "to": to, "content": content,
                            "hash": code, "reason": prop.get("reason", ""),
                            **approval_cards.facts(None, ("once",))})   # 批文绑着这条内容、只能发一次，没有更长的范围
        if not isinstance(answer, dict) or answer.get("decision") != "approve":
            return False
        if answer.get("hash") == code:
            return True


PEER_TIMEOUT_S = 25   # 提议要等小模型审查，发送要等投递；逐跳时限见 services/sentinel/forward.py


def _card_code(peer: str, to: str, content_hash: str) -> str:
    """这张卡自己的核对码。不能直接用内容哈希：闸门那张卡的核对码也是它，两张就分不开了。"""
    return approval.digest(f"held message {peer} -> {to}: {content_hash}")


def _register_decision(content: str, to: str, content_hash: str, decision: str) -> dict:
    """主人的决定经主 agent 通道登记到 sentinel。"""
    return edge_client.request(
        "/human-decision", {"hash": content_hash, "payload": content, "decision": decision, "to": to},
        main_agent=True)


def _send(peer: str, to: str, content: str, content_hash: str, passed: str) -> str:
    """凭内容哈希发送并投递。passed 是放行的依据，开头这几个字也是「办成了」的判据（见 track）。"""
    sent = edge_client.request(f"/send-{peer}", {"payload": content, "approval_hash": content_hash, "to": to},
                               main_agent=True, timeout=PEER_TIMEOUT_S)
    if "error" in sent:
        return f"{passed}，但发送失败，没有送达：{sent}"
    cells.touch(f"peer-{peer}")
    if not sent.get("delivered"):
        return (f"{passed}，但对方暂时收不到，还没有送达。消息已经存进发件箱，系统会自动重试，最多一天；"
                f"不要重发，照实告诉用户还没送到。消息编号 {sent.get('message_id')}")
    return f"{passed}，已发送并投递。内容哈希 {content_hash[:16]}…，回执：{sent}"
