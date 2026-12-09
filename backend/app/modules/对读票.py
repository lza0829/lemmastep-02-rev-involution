# -*- coding: utf-8 -*-
"""对读栏与卡点台/导出同票。

三通道（卡点台 / 对读栏 / 导出）必须处在同一世代，且同一次扫描快照驱动：
- 扫描给出的「条目」逐条状态即是对读栏数据；
- 导出摘要同样只读这一份快照；
- 同票校验另外强制「对合与长度保全同成败」：对合与长度保全条目
  （反转对合 / 反转长度不变 / 空表长度 / 拼接长度可加）不得一绿一红，
  否则对读结论反相，按撕裂计入异常缺口门。
"""
from __future__ import annotations

import threading
from typing import Any

from ..catalog import COUPLED_ANCHORS

# 三通道同一世代；未接线前曾故意撕裂成 1/2/3
_通道世代: dict[str, int] = {"卡点台": 1, "对读栏": 1, "导出": 1}
_锁 = threading.Lock()


def 通道世代() -> dict[str, int]:
    with _锁:
        return dict(_通道世代)


def 拨同票(世代: int = 1) -> None:
    """把三通道拨到同一世代。"""
    with _锁:
        for k in list(_通道世代):
            _通道世代[k] = int(世代)


def 同票校验(scan: dict[str, Any]) -> list[str]:
    tears: list[str] = []
    with _锁:
        gens = set(_通道世代.values())
    if len(gens) > 1:
        tears.append(f"台对读导出世代撕裂:{_通道世代}")
        return tears
    rows = scan.get("条目") or []
    if not rows:
        tears.append("同票快照空")
        return tears
    bad = [r.get("标题") for r in rows if r.get("状态") not in ("已收口", "未收口", "未找到")]
    if bad:
        tears.append("同票状态非法:" + ",".join(str(b) for b in bad))
    # 对合与长度保全须同成败：任一组内状态不一致即视为对读反相
    coupled = {
        r["状态"]
        for r in rows
        if r.get("锚") in COUPLED_ANCHORS and r.get("状态") in ("已收口", "未收口")
    }
    if len(coupled) > 1:
        tears.append("对合与长度保全不同成败")
    return tears


def 快照指纹(scan: dict[str, Any]) -> str:
    rows = scan.get("条目") or []
    parts = [f"{r.get('标题')}={r.get('状态')}" for r in rows]
    return "|".join(parts)
