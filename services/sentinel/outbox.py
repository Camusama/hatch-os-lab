"""持久发件箱：批过的消息先落库再投递，对方暂时收不到就一直重试，最多一天。

放进发件箱（put）和核销批文在同一个事务里（approval_store.spend），所以不会出现「批文用掉了、消息却没了」。
每次投递前先把次数和下次时间记下来：投到一半这里崩了，重启后会再投一次，由收方按消息编号认出是同一条。
"""
import os
import threading
import time

import forward
import policy_store
from storage import pg

EDGE_DELIVER_TOKEN = os.environ.get("EDGE_DELIVER_TOKEN", "")   # 投递时出示给 edge
POLL_S = 3
FIRST_RETRY_S, MAX_RETRY_S = 5, 300   # 5 秒起翻倍，5 分钟封顶
WAITING = "delivered_at is null and failed_at is null"
GENERATION_NOW = "(select generation from connections where alias = %s || '-link')"   # 发送方的关系现在是第几代


def put(c, digest, payload, sender, to):
    """放进发件箱，返回消息编号。c 是核销批文的那个事务。"""
    return str(c.execute("insert into outbox (approval_hash, payload, sender, to_target, sender_generation) "
                         f"values (%s, %s, %s, %s, {GENERATION_NOW}) returning id",
                         (digest, payload, sender, to, sender)).fetchone()[0])


def _claim(message_id):
    """占住这一次投递：没到时间、别处正在投、已经有结局的都拿不到。返回 (内容, 谁发的, 发给谁, 过期没有, 是不是上一代批的)。"""
    with pg() as c:
        return c.execute(
            "update outbox set attempts = attempts + 1, "
            "next_try_at = now() + make_interval(secs => least(%s * power(2, attempts), %s)) "
            f"where id = %s and next_try_at <= now() and {WAITING} "
            "returning payload, sender, to_target, expires_at <= now(), "
            "coalesce(sender_generation <> (select generation from connections where alias = outbox.sender || '-link'), false)",
            (FIRST_RETRY_S, MAX_RETRY_S, message_id)).fetchone()


def _finish(message_id, column, error=None):
    with pg() as c:
        c.execute(f"update outbox set {column} = now(), last_error = %s where id = %s", (error, message_id))


def _cut_off(sender):
    """发送方的连接断开了、或被整个封住了：批过的也不再替它送。查不到等级不算，留着下次再看。"""
    return policy_store.caller_level(sender) == "sealed" or not policy_store.scope_of(sender).get("allowed_actions")


def deliver(message_id):
    """投一次。返回回执；没送到返回 None，之后由后台接着试。"""
    claimed = _claim(message_id)
    if not claimed:
        return None
    payload, sender, to, expired, outdated = claimed
    if expired or outdated or _cut_off(sender):
        _finish(message_id, "failed_at", "过了一天还没送到" if expired else
                "这条是上一段连接里批的" if outdated else "发送方的连接已断开")
        return None
    try:
        receipt = forward.call_once(forward.EDGE + "/deliver",
                                    {"payload": payload, "from": sender, "to": to, "message_id": message_id},
                                    forward.DELIVER_TIMEOUT_S, {"X-Deliver-Token": EDGE_DELIVER_TOKEN})
    except Exception as e:
        print(f"[outbox] {message_id} not delivered yet: {e}", flush=True)
        with pg() as c:
            c.execute("update outbox set last_error = %s where id = %s", (str(e)[:300], message_id))
        return None
    _finish(message_id, "delivered_at")
    return receipt


def retry_due(audit):
    """到点的都投一遍。audit 记下补送成功的。"""
    with pg() as c:
        due = [str(r[0]) for r in c.execute(
            f"select id from outbox where next_try_at <= now() and {WAITING} order by created_at limit 20")]
    for message_id in due:
        if deliver(message_id):
            audit({"caller": "sentinel", "action": "outbox-retry", "message_id": message_id, "verdict": "delivered"})


def start(audit):
    def loop():
        while True:
            time.sleep(POLL_S)
            try:
                retry_due(audit)
            except Exception as e:   # 库暂时连不上：下一轮再来
                print(f"[outbox] retry round failed: {e}", flush=True)
    threading.Thread(target=loop, daemon=True).start()
