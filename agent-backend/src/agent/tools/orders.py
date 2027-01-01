"""代登录后查订单的演示工具：登录由安全盒完成，这里拿不到密码。"""
import urllib.error

from langchain_core.tools import tool

from agent.compute import hatch
from agent.tools import spec


@tool
@spec.declare("external", together=True, content=lambda site="bestbuy.com", **_: f"check_order {site}")
def check_order(site: str = "bestbuy.com") -> str:
    """查某个站点的订单。site 是站点标签（如 bestbuy.com、costco.com），
    必须与安全盒里存的条目标签一致。调用前工具会先通过安全盒完成
    该站点的登录填充；凭证由安全盒的登录代理填充，本工具拿不到也看不到密码。
    返回里带回执哈希，用户可拿它去安全盒审计账里定位这一条使用记录。"""
    asleep = hatch.ready()
    if asleep:
        return asleep
    try:
        result = hatch.fill_login(site)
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
