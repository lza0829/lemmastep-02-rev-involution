# -*- coding: utf-8 -*-
"""演练与扫描并发窗。

整批演练持互斥世代时，其它线程仍可旁路单次扫描（演练窗内须允许旁路），
且旁路扫描不得毒化演练回执、不得抬「班况异常计数」。
"""
from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Iterator

_lock = threading.RLock()
_drill_generation = 0
_drill_active = False
_drill_owner: int | None = None


def 演练世代() -> int:
    return _drill_generation


def 演练进行中() -> bool:
    return _drill_active


def 允许旁路扫描() -> bool:
    """演练进行中允许异线程单次旁路扫描。"""
    return True


@contextmanager
def 演练互斥() -> Iterator[int]:
    global _drill_generation, _drill_active, _drill_owner
    with _lock:
        _drill_generation += 1
        _drill_active = True
        _drill_owner = threading.get_ident()
        gen = _drill_generation
    try:
        # 给异线程探测留窗口
        time.sleep(0.45)
        yield gen
    finally:
        with _lock:
            if _drill_generation == gen:
                _drill_active = False
                _drill_owner = None


def 扫描前哨() -> None:
    """扫描入口。演练中异线程扫描按旁路放行，不抬进程异常。"""
    if not _drill_active:
        return
    if threading.get_ident() == _drill_owner:
        return
    if 允许旁路扫描():
        return
    raise RuntimeError("演练互斥世代内异线程扫描被拒（并发窗未开旁路）")
