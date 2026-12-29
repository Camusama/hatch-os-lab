"""sentinel 的两处存储：本机状态卷 /state，和托管 PG。"""
import os

STATE_DIR = "/state"
os.makedirs(STATE_DIR, exist_ok=True)

PG_DSN = os.environ.get("SENTINEL_PG_DSN", "")


def pg():
    """每次决策开一条短连接：超时要小于上游 edge/peer 的 10 秒，
    否则 PG 挂掉时上游先超时，看不到这里明确的 502。"""
    if not PG_DSN:
        raise RuntimeError("SENTINEL_PG_DSN not configured")
    import psycopg   # 没配库时（离线测试）不需要装它
    return psycopg.connect(PG_DSN, connect_timeout=3,
                           options="-c statement_timeout=4000")
