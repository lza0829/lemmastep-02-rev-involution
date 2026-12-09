# -*- coding: utf-8 -*-
"""收口算不算过的权威账。

只选一轴贯通：本台选定「扫描」为权威轴——证册廊、卡点台、对读栏、导出
都读同一次扫描的条目状态，长度账也跟证册里独立的已收口条目走，不再另立
「对合收口票上的长度证」。
证明助手不是第二把尺子而是同轴复核：有 lake/lean 时助手构建失败即判未过
（防止扫描绿而助手崩）；无助手时显式标为不可用，结论仍由扫描轴给出。
"""
from __future__ import annotations

from typing import Any

_AXIS = "扫描"


def 选定权威() -> str:
    """返回 '扫描' 或 '助手'。"""
    return _AXIS


def 整包是否过(scan: dict[str, Any]) -> bool | None:
    axis = 选定权威()
    if axis not in ("扫描", "助手"):
        return None
    smuggle = int((scan.get("统计") or {}).get("偷渡句") or 0)
    if smuggle != 0:
        return False
    helper = scan.get("助手") or {}
    # 助手可用且实际跑过命令时才纳入判定；未装工具不硬红，也不假绿
    if helper.get("命令") and not helper.get("整包绿"):
        return False
    if axis == "扫描":
        return not bool(scan.get("异常条目"))
    return int((scan.get("统计") or {}).get("未收口") or 0) == 0
