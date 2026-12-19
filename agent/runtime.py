"""Small runtime pieces shared by the orchestration: trace, budget, best, bench."""

from __future__ import annotations

import json
import os
import threading
import time

#: 内部档位 → 对外等级。1=有代码但编译不过，与"空"同属 L0，仍保留档位差以便落盘。
LEVELS = {0: "L0", 1: "L0", 2: "L1", 3: "L2"}


class Trace:
    """Append-only JSONL；每行 flush，被 kill 也不丢。

    统一的公共字段（顺序固定：tool 在最前，ts 在最后）：
        tool   工具名
        rc     返回值；不适用时**不写这个字段**（不是写 null）
        round  当前迭代轮次，从 1 开始；judge 的 verify 没通过时 +1。
               **只记录主生成循环内部的事件**：循环之前的准备阶段
               （env/ports/parse/load_skill/skills/spec 等）与交付出口
               （agent/done、agent/stop）不带这个字段。
        ts     Unix 时间戳（浮点秒）
    调用方只写工具自己的字段，公共字段由这里补。
    """

    def __init__(self, path: str):
        self._fh = open(path, "w", encoding="utf-8")
        self._lock = threading.Lock()
        self.round = 0        # 0 = 不在主生成循环里：这时不记 round 字段

    def write(self, tool: str, rc=None, **fields) -> None:
        row = {"tool": tool}
        if rc is not None:
            row["rc"] = rc
        row.update(fields)
        if self.round:
            row["round"] = self.round
        row["ts"] = round(time.time(), 3)
        with self._lock:
            if self._fh.closed:      # 收尾线程可能已经关掉日志
                return
            self._fh.write(json.dumps(row, ensure_ascii=False) + "\n")
            self._fh.flush()

    def next_round(self) -> int:
        """进入下一轮迭代（judge 的 verify 未通过时调用）。"""
        self.round = (self.round or 1) + 1
        return self.round

    def close(self) -> None:
        try:
            self._fh.close()
        except OSError:
            pass


class Budget:
    """共享墙钟。``sub(seconds, reserve)`` 给某个阶段一个同源的子预算。

    ``total`` 已经在构造时扣掉了 ``AGENT_RESERVE_S``，所以 ``left() <= 0`` 就是
    "进入预留时间"——守护线程据此强制交付。
    """

    def __init__(self, total: float):
        self.started = time.monotonic()
        self.total = total
        self.stop = threading.Event()

    def elapsed(self) -> float:
        return time.monotonic() - self.started

    def left(self) -> float:
        return self.total - self.elapsed()

    def expired(self) -> bool:
        return self.left() <= 0 or self.stop.is_set()

    def call_timeout(self, cap: float) -> float:
        return max(8.0, min(cap, self.left() - 5.0))

    def sub(self, seconds: float, reserve: float = 60.0) -> "Budget" | None:
        # 花掉这段之后还要留 `reserve` 秒收尾，剩余不足 20 s 就不给了
        left = self.left() - reserve
        if left <= 20:
            return None
        view = Budget.__new__(Budget)
        view.started, view.stop = self.started, self.stop
        view.total = min(self.total, self.elapsed() + min(seconds, left))
        return view


class Best:
    """Highest level reached so far; within a level, fewer mismatches wins.

    ``mismatches`` is the count measured on this very code (``None`` = not measured).
    A code that compiles but fails 50 samples is a better deliverable than one that
    compiles and was never simulated, so the tie-break is deliberate: same level plus a
    smaller count replaces the previous file.  Without it a freshly generated variant
    with fewer mismatches would never reach ``solution.v``, because the level does not
    change.
    """

    def __init__(self, path: str, trace: Trace):
        self.path, self.trace = path, trace
        self.code, self.level, self.mismatches = "", 0, None

    def offer(self, code: str, level: int, why: str = "",
              mismatches: int | None = None) -> bool:
        better = level > self.level or (
            level == self.level and mismatches is not None
            and (self.mismatches is None or mismatches < self.mismatches))
        if not code or not better:
            return False
        self.code, self.level, self.mismatches = code, level, mismatches
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(code)
        os.replace(tmp, self.path)
        self.trace.write(tool="best", level=LEVELS[level], why=why,
                         mismatches=mismatches)
        return True

    def flush(self) -> None:
        """把当前最好的代码再写一次盘（幂等）：崩溃兜底和超时收尾都调它。"""
        if not self.code:
            return
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(self.code)
        os.replace(tmp, self.path)


class Bench:
    """一个可回放的 judge 判据：测试台、期望值来源与激励。"""

    def __init__(self, kind: str, tb: str, ticks=None, aux=None, notes=None):
        self.kind, self.tb = kind, tb
        self.ticks = ticks or []
        self.aux = aux or {}
        # 每拍的期望状态（仅状态机判据有）：修复阶段把"当前态→期望次态"一并给模型。
        self.notes = notes or []
