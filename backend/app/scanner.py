# -*- coding: utf-8 -*-
"""扫描证明源：缺口 / 偷渡 / 收口状态；可选调用 lake。"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .catalog import COUPLED_ANCHORS, DRILLS, ENTRIES, PACKS
from .modules import 并发窗 as concurrent_win
from .modules import 邻包隔离 as pack_iso

# 队内黑话不进对外文案；扫描仍认常见未收口/偷渡标记
GAP_PATTERNS = [
    re.compile(r"\bsorry\b"),
    re.compile(r"\badmit\b"),
    re.compile(r"\bunimplemented\b", re.I),
]
SMUGGLE_PATTERNS = [
    re.compile(r"\baxiom\b"),
    re.compile(r"\bconstant\b\s+\w+\s*:"),  # 粗检：新增常量声明偷渡
]


@dataclass
class ScanStats:
    check_count: int = 0
    drill_count: int = 0
    process_faults: int = 0
    last_check_ms: float = 0.0
    last_ok: bool = False
    history: list[dict[str, Any]] = field(default_factory=list)


class ProofWorkspace:
    def __init__(self, proofs_dir: Path):
        self.proofs_dir = Path(proofs_dir)
        self.stats = ScanStats()
        self._lake = shutil.which("lake")
        self._lean = shutil.which("lean")
        self._sealed_snapshot: set[str] | None = None
        self._touch_pack: str | None = None
        self._helper_lock = threading.Lock()
        self._helper_source_key: str | None = None
        self._helper_result: tuple[bool, str] | None = None
        self._helper_thread: threading.Thread | None = None
        self._helper_build_lock = threading.Lock()  # 同一时刻只允许一个 lake 构建

    def remember_sealed(self, scan: dict[str, Any] | None = None) -> set[str]:
        scan = scan or self.full_scan()
        sealed = {r["标题"] for r in (scan.get("条目") or []) if r.get("状态") == "已收口"}
        self._sealed_snapshot = sealed
        return sealed

    def set_touch_pack(self, pack: str | None) -> None:
        self._touch_pack = pack

    def list_lean_files(self) -> list[Path]:
        # 只认证明源，不把 .lake 构建产物算进源指纹。
        # 9p/网络盘上 pathlib.rglob 很慢，改用 os.walk 并跳过构建目录。
        out: list[Path] = []
        for root, dirs, files in os.walk(self.proofs_dir):
            dirs[:] = [d for d in dirs if d != ".lake"]
            for name in files:
                if name.endswith(".lean"):
                    out.append(Path(root) / name)
        out.sort()
        return out

    def _read(self, rel: str) -> str:
        p = self.proofs_dir / rel
        if not p.exists():
            # also try under Lemmastep
            return ""
        return p.read_text(encoding="utf-8")

    def scan_file_gaps(self, text: str) -> list[tuple[str, int]]:
        """Return (kind, line_no) for gap/smuggle."""
        hits = []
        for i, line in enumerate(text.splitlines(), 1):
            # strip comments
            code = re.sub(r"--.*$", "", line)
            for pat in GAP_PATTERNS:
                if pat.search(code):
                    hits.append(("缺口", i))
                    break
            for pat in SMUGGLE_PATTERNS:
                if pat.search(code):
                    hits.append(("偷渡", i))
                    break
        return hits

    @staticmethod
    def _anchor_pattern(anchor: str) -> re.Pattern[str]:
        # 允许「锚」后带后缀标识（如 reverse_reverse / reverse_reverse_gap）：
        # 旧锚收口时若沿用同名声明，扫描仍能按前缀认领同一条目。
        return re.compile(
            rf"(theorem|lemma)\s+{re.escape(anchor)}(?=\s|_|\b)[\s\S]*?"
            rf"(?=\n(?:theorem|lemma|end|namespace|inductive|def)\b|\Z)",
            re.M,
        )

    def theorem_has_gap(self, text: str, anchor: str) -> bool | None:
        """Find theorem block by anchor; True if gap marker inside until next theorem/end."""
        m = self._anchor_pattern(anchor).search(text)
        if not m:
            return None
        body = m.group(0)
        for gp in GAP_PATTERNS:
            if gp.search(body):
                return True
        return False

    def _源指纹(self) -> str:
        """源指纹：路径 + mtime + 大小，免去每次扫描重读全文。"""
        h = hashlib.sha256()
        for p in self.list_lean_files():
            try:
                rel = str(p.relative_to(self.proofs_dir))
                st = p.stat()
            except (OSError, ValueError):
                continue
            h.update(rel.encode("utf-8"))
            h.update(b"\0")
            h.update(f"{st.st_mtime_ns}:{st.st_size}".encode("ascii"))
            h.update(b"\0")
        return h.hexdigest()

    def 预热助手(self) -> None:
        """启动时在后台起一次构建（不阻塞服务启动）。"""
        tool = self._lake or self._lean
        if not tool:
            return
        key = self._源指纹()
        with self._helper_lock:
            if self._helper_thread is None or not self._helper_thread.is_alive():
                self._helper_thread = threading.Thread(
                    target=self._助手构建, args=(key,), daemon=True, name="证明助手预热"
                )
                self._helper_thread.start()

    def _助手快照(self) -> dict[str, Any]:
        """非阻塞读助手结论：源变后后台构建，构建期间如实报「进行中」不谎绿。"""
        tool = self._lake or self._lean
        if not tool:
            return {"可用": False, "命令": False, "整包绿": False, "说明": "未检测到 lake/lean，助手不可用"}
        key = self._源指纹()
        with self._helper_lock:
            if self._helper_source_key == key and self._helper_result is not None:
                ok, detail = self._helper_result
                return {"可用": True, "命令": True, "整包绿": ok, "说明": detail}
            if self._helper_thread is None or not self._helper_thread.is_alive():
                self._helper_thread = threading.Thread(
                    target=self._助手构建, args=(key,), daemon=True, name="证明助手"
                )
                self._helper_thread.start()
            return {
                "可用": True,
                "命令": True,
                "整包绿": False,
                "说明": "助手构建进行中（尚未出结论，不谎绿）",
            }

    def _助手构建(self, key: str) -> None:
        tool = self._lake or self._lean
        env = {**os.environ}
        bin_dir = str(Path(tool).resolve().parent)
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        timeout = float(os.environ.get("助手构建上限秒") or 300)
        if self._lake:
            try:
                # 串行化：并发 lake 构建会写坏同一份 .lake 配置
                with self._helper_build_lock:
                    root = self._构建镜像(key)
                    r = subprocess.run(
                        [self._lake, "build"],
                        cwd=str(root),
                        capture_output=True,
                        text=True,
                        timeout=timeout,
                        env=env,
                    )
                out = r.stdout + r.stderr
                if r.returncode != 0:
                    tail = out.strip().splitlines()
                    head = next(
                        (ln for ln in tail if "error" in ln.lower()),
                        tail[-1] if tail else "",
                    )
                    result = (False, f"助手构建失败:{head[:160]}")
                else:
                    bad = self._不应留缺口处的s事项(out)
                    if bad:
                        result = (False, "助手仍见应收口缺口:" + bad[:160])
                    else:
                        result = (True, "助手整包通过（卡点处 sorry 不计）")
            except Exception as ex:  # noqa: BLE001
                result = (False, f"助手调用异常: {ex}")
        else:
            result = (False, "仅有 lean 无 lake，助手轴按扫描轴结论")
        with self._helper_lock:
            self._helper_source_key = key
            self._helper_result = result

    def _不应留缺口处的s事项(self, build_log: str) -> str:
        """助手构建日志里，落在「期望收口」锚点上的 sorry 才算缺口。

        卡点自身允许 sorry（证册期望收口=否），助手与扫描只认同一把尺。
        """
        by_basename = {Path(p["文件锚"]).name: p["编号"] for p in PACKS}
        texts = {p["编号"]: self._read(p["文件锚"]) for p in PACKS}
        expected_sealed = [e for e in ENTRIES if e["期望收口"]]
        bad: list[str] = []
        for line in build_log.splitlines():
            if "declaration uses 'sorry'" not in line:
                continue
            m = re.search(r"([^/\s:]+\.lean):(\d+):\d+", line)
            if not m:
                continue
            fname, lineno = m.group(1), int(m.group(2))
            pack = by_basename.get(fname)
            if not pack:
                continue
            lines = texts[pack].splitlines()
            if lineno - 1 >= len(lines):
                continue
            owner = None
            for j in range(lineno - 1, -1, -1):
                mm = re.search(r"(?:theorem|lemma)\s+(\w+)", lines[j])
                if mm:
                    owner = mm.group(1)
                    break
            if owner and any(self._锚覆盖(owner, e["锚"]) for e in expected_sealed):
                bad.append(f"{fname}:{lineno}({owner})")
        return ",".join(sorted(set(bad)))

    @staticmethod
    def _锚覆盖(name: str, anchor: str) -> bool:
        return bool(re.match(rf"{re.escape(anchor)}(?=\s|_|\b)", name))

    def _构建镜像(self, key: str) -> Path:
        """把证明源镜像到独立目录构建：只读挂载与陈旧 .lake 都不会污染助手判定。

        固定一个镜像目录并增量同步：源变后 lake 只重编受影响模块，
        避免每换一版源都冷启动整车构建。
        """
        root = Path(os.environ.get("助手构建目录") or "/tmp/lemmastep-helper")
        marker = root / ".源指纹"
        # 指纹不带 pid：重启后同一份源可复用既有构建缓存
        if marker.exists() and marker.read_text(encoding="utf-8").strip() == key:
            return root
        root.mkdir(parents=True, exist_ok=True)
        keep = {"lakefile.lean", "lean-toolchain", "Lemmastep.lean"}
        for name in keep:
            src = self.proofs_dir / name
            if src.exists():
                shutil.copy2(src, root / name)
        dest = root / "Lemmastep"
        dest.mkdir(exist_ok=True)
        # 只镜像 Lemmastep/ 下的证明源（保持相对子路径）；根级 lakefile/入口不重复拷入，
        # 否则 globs 会把它们当子模块，每次冷编多出两个模块。
        wanted = set()
        base = self.proofs_dir / "Lemmastep"
        for p in self.list_lean_files():
            try:
                rel = p.relative_to(base)
            except ValueError:
                continue
            wanted.add(rel)
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest / rel)
        for old in dest.rglob("*.lean"):
            if old.relative_to(dest) not in wanted:
                old.unlink()
        marker.write_text(key, encoding="utf-8")
        return root

    def full_scan(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        entry_rows = []
        gap_n = 0
        sealed_n = 0
        smuggle_n = 0
        unknown = 0
        file_hits: list[dict[str, Any]] = []

        try:
            concurrent_win.扫描前哨()
        except Exception as ex:  # noqa: BLE001
            self.stats.process_faults += 1
            ms = (time.perf_counter() - t0) * 1000
            self.stats.check_count += 1
            self.stats.last_check_ms = ms
            self.stats.history.append(
                {
                    "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "动作": "整包扫描",
                    "耗时毫秒": round(ms, 2),
                    "结果": f"并发窗拒扫: {ex}",
                }
            )
            return {
                "条目": [],
                "扫描命中": [],
                "统计": {"已收口": 0, "未收口": 0, "偷渡句": 0, "未找到": 0, "卡点应留": 0},
                "助手": {"可用": False, "说明": str(ex), "整包绿": False},
                "异常条目": [f"并发窗拒扫:{ex}"],
                "耗时毫秒": round(ms, 2),
                "底座对齐": False,
                "演练世代": concurrent_win.演练世代(),
                "邻包违规": [],
            }

        texts: dict[str, str] = {}
        for p in PACKS:
            texts[p["编号"]] = self._read(p["文件锚"])

        for e in ENTRIES:
            text = texts.get(e["包"], "")
            has_gap = self.theorem_has_gap(text, e["锚"])
            if has_gap is None:
                status = "未找到"
                unknown += 1
                sealed = False
            elif has_gap:
                status = "未收口"
                gap_n += 1
                sealed = False
            else:
                status = "已收口"
                sealed_n += 1
                sealed = True
            entry_rows.append(
                {
                    "包编号": e["包"],
                    "锚": e["锚"],
                    "标题": e["标题"],
                    "角色": e["角色"],
                    "状态": status,
                    "期望收口": "是" if e["期望收口"] else "否（卡点）",
                }
            )

        for p in PACKS:
            text = texts[p["编号"]]
            for kind, line in self.scan_file_gaps(text):
                if kind == "偷渡":
                    smuggle_n += 1
                file_hits.append(
                    {
                        "包名": p["包名"],
                        "种类": kind,
                        "行号": line,
                        "说明": "扫描命中未收口或偷渡标记",
                    }
                )

        # 助手轴：与扫描轴同成败。真实构建在后台按源指纹跑，本函数只读结论。
        helper = self._助手快照()

        ms = (time.perf_counter() - t0) * 1000
        self.stats.check_count += 1
        self.stats.last_check_ms = ms
        expected_gaps = {e["锚"] for e in ENTRIES if not e["期望收口"]}
        unexpected = []
        for e in ENTRIES:
            text = texts.get(e["包"], "")
            has_gap = self.theorem_has_gap(text, e["锚"])
            if e["期望收口"] and has_gap:
                unexpected.append(e["标题"])
            if (not e["期望收口"]) and has_gap is False:
                unexpected.append(e["标题"] + "（卡点被提前收口）")

        neighbor_hits = pack_iso.校验邻包保全(
            self._sealed_snapshot, {"条目": entry_rows}, self._touch_pack
        )
        if neighbor_hits:
            unexpected.extend(neighbor_hits)

        ok = smuggle_n == 0 and not unexpected and self.stats.process_faults == 0
        self.stats.last_ok = ok
        row = {
            "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
            "动作": "整包扫描",
            "耗时毫秒": round(ms, 2),
            "结果": "门闩可过" if ok else "未过",
        }
        self.stats.history.append(row)

        return {
            "条目": entry_rows,
            "扫描命中": file_hits,
            "统计": {
                "已收口": sealed_n,
                "未收口": gap_n,
                "偷渡句": smuggle_n,
                "未找到": unknown,
                "卡点应留": len(expected_gaps),
            },
            "助手": helper,
            "异常条目": unexpected,
            "耗时毫秒": round(ms, 2),
            "底座对齐": ok,
            "演练世代": concurrent_win.演练世代(),
            "邻包违规": neighbor_hits,
        }

    def run_drill(self, code: str, scan: dict[str, Any] | None = None) -> dict[str, Any]:
        meta = next((d for d in DRILLS if d["编号"] == code), None)
        if not meta:
            raise ValueError(f"未知演练 {code}")
        t0 = time.perf_counter()
        fault = 0
        # 同一批演练由一份快照驱动，避免逐条重复整包扫描叠加耗时
        scan = scan or self.full_scan()
        anchor = meta["锚"]
        if anchor == "*":
            smuggle = scan["统计"]["偷渡句"]
            ok = smuggle == 0 and fault == 0
            detail = "偷渡句清零" if ok else f"仍有偷渡 {smuggle}"
            checks = {"偷渡句": smuggle, "收口成功": ok}
        else:
            # 期望收口=是 → 演练核对「已收口」；期望收口=否 → 核对「缺口仍可见」
            meta_entry = next((e for e in ENTRIES if e["锚"] == anchor), None)
            want_sealed = bool(meta_entry and meta_entry.get("期望收口"))
            title_map = {e["锚"]: e["标题"] for e in ENTRIES}
            row = next((r for r in scan["条目"] if r["标题"] == title_map.get(anchor)), None)
            status = row["状态"] if row else "未找到"
            if want_sealed:
                # 收口必须可对读：对合收口时长度保全一侧不得仍红
                coupled_gap = [
                    r["标题"]
                    for r in scan["条目"]
                    if r.get("锚") in COUPLED_ANCHORS and r.get("状态") == "未收口"
                ] if anchor in COUPLED_ANCHORS else []
                ok = (
                    status == "已收口"
                    and scan["统计"]["偷渡句"] == 0
                    and not coupled_gap
                    and bool(scan.get("助手", {}).get("整包绿", True))
                )
                detail = (
                    "目标已收口"
                    if ok
                    else f"目标非已收口({status})或对合/长度保全不同成败或助手未绿"
                )
                checks = {
                    "已收口": status == "已收口",
                    "偷渡句": scan["统计"]["偷渡句"],
                    "对合长度同成败": not coupled_gap,
                    "助手整包绿": bool(scan.get("助手", {}).get("整包绿", True)),
                    "收口成功": ok,
                }
            else:
                is_gap = status == "未收口"
                ok = bool(is_gap) and scan["统计"]["偷渡句"] == 0
                detail = "卡点缺口可见" if ok else "缺口不可见或存在偷渡"
                checks = {"缺口可见": bool(is_gap), "偷渡句": scan["统计"]["偷渡句"], "收口成功": ok}
        ms = (time.perf_counter() - t0) * 1000
        self.stats.drill_count += 1
        self.stats.history.append(
            {
                "时间": time.strftime("%Y-%m-%d %H:%M:%S"),
                "动作": f"演练 {code}",
                "耗时毫秒": round(ms, 2),
                "结果": "成功" if ok else "未过",
            }
        )
        return {
            "编号": code,
            "标题": meta["标题"],
            "耗时毫秒": round(ms, 2),
            "进程异常": fault,
            "核对通过": ok,
            "核对": checks,
            "说明": detail,
        }

    def run_all_drills(self) -> dict[str, Any]:
        results = []
        t0 = time.perf_counter()
        faults_before = self.stats.process_faults
        with concurrent_win.演练互斥() as gen:
            shared = self.full_scan()
            for d in DRILLS:
                results.append(self.run_drill(d["编号"], scan=shared))
        ms = (time.perf_counter() - t0) * 1000
        # 演练回执本身写 0；窗内异线程拒扫会抬 process_faults，必须计入整批
        faults = sum(int(r["进程异常"]) for r in results) + max(
            0, self.stats.process_faults - faults_before
        )
        fails = sum(1 for r in results if not r["核对通过"])
        return {
            "明细": results,
            "耗时毫秒": round(ms, 2),
            "进程异常合计": faults,
            "未过条数": fails,
            "整批通过": faults == 0 and fails == 0,
            "演练世代": gen,
        }

    def catalog_view(self) -> dict[str, Any]:
        scan = self.full_scan()
        packs = []
        for p in PACKS:
            rows = [r for r in scan["条目"] if r["包编号"] == p["编号"]]
            packs.append(
                {
                    "编号": p["编号"],
                    "包名": p["包名"],
                    "说明": p["说明"],
                    "条目数": len(rows),
                    "未收口": sum(1 for r in rows if r["状态"] == "未收口"),
                    "已收口": sum(1 for r in rows if r["状态"] == "已收口"),
                }
            )
        return {"包": packs, "条目": scan["条目"]}

    def aux_view(self) -> list[dict[str, Any]]:
        scan = self.full_scan()
        return [r for r in scan["条目"] if r["角色"] == "辅助条目"]

    def gap_view(self) -> list[dict[str, Any]]:
        scan = self.full_scan()
        return [r for r in scan["条目"] if r["状态"] == "未收口"]
