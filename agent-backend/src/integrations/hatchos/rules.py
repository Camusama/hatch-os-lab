"""装在别处的那套 HatchOS 有自己的库，不知道主人在这边定了什么。每次请它做事，把规矩一起带过去。

Agent 那边写（agent/policy/handover.py），送信的带（integrations/sprites/hatchos.py）：
  {"levels": {谁: 审批等级}, "grant": 这次批准的内容的哈希，没有是 None}"""
import contextvars

carried: contextvars.ContextVar[dict | None] = contextvars.ContextVar("owner_rules", default=None)
