# -*- coding: utf-8 -*-
"""导出摘要是否与门槛同快照。

接线后必须与 gates 全绿同真假，并与对读栏同票：导出前拨同世代，
结论只认「全部门槛通过」——异常缺口红时不得借「偷渡为 0」谎绿。
"""
from __future__ import annotations

from typing import Any

from . import 对读票


def 摘要是否通过(scan: dict[str, Any], gates: dict[str, Any]) -> bool | None:
    对读票.拨同票(1)
    if len(set(对读票.通道世代().values())) > 1:
        return False
    if not gates:
        return False
    # 与门槛同真假：任一门槛红（含异常缺口/对读撕裂）即不得通过
    return all(bool(g.get("通过")) for g in gates.values())


def 备注行(scan: dict[str, Any]) -> list[str]:
    rows = scan.get("条目") or []
    if not rows:
        return []
    sealed = [r["标题"] for r in rows if r.get("状态") == "已收口"]
    gaps = [r["标题"] for r in rows if r.get("状态") == "未收口"]
    notes = [
        f"长度账：长度侧已收口 {len(sealed)} 条，卡点仍留 {len(gaps)} 条（跟独立已收口条目走，不另立票）",
        "对读备注：卡点台/对读栏/导出同世代同快照",
    ]
    tears = 对读票.同票校验(scan)
    if tears:
        notes.append("对读备注：" + "；".join(tears))
    return notes
