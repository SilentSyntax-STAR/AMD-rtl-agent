"""确定性工具层：端口契约、Vivado 工具链、接口守卫、测试台校验、补丁。

本模块是全 agent 唯一与"外部确定性世界"打交道的地方：
    * 端口模型（Ports / split_ports / ports_from_prompt）——题面与 RTL 共用的接口契约；
    * RtlToolchain —— xvlog/xelab/xsim 的薄封装（判据只有仿真，不做综合）；
    * 接口守卫（interface_guard）——只改头的机械修复 + 以提示为主的接口核对；
    * xsim 运行器（simulate）—— 五值裁决，区分"设计错"与"环境坏"；
    * 测试台校验（stub_dut / validate_testbench）——用全零桩确认 TB 能跑；
    * 补丁（has_diffpatch / diffpatch_apply）——SEARCH/REPLACE 最小改动；
      模型侧工具名与 trace 事件名统一为 diffpatch。
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import tempfile
from dataclasses import dataclass, field


# 时钟/复位端口的命名规则（大小写不敏感）。split_ports 用它把端口分成三类。
CLOCK_RE = re.compile(r"^(clk|clock|ck|clk_i|clock_i|clk_in|i_clk)$", re.I)
RESET_RE = re.compile(
    r"^(n?reset|n?rst|resetn|rstn|areset|aresetn|sreset|sresetn|srst|srstn"
    r"|rst_n|reset_n|rst_ni|reset_ni|syn_reset|sync_reset)(_?\w*)?$", re.I)


# ------------------------------------------------------------------ 端口模型

@dataclass
class Ports:
    """一道题的端口契约：时钟/复位认出来，其余按输入输出分组。"""

    name: str = "TopModule"
    clock: str | None = None
    reset: str | None = None
    reset_active: int = 1
    reset_kind: str = ""          # "async" / "sync"（题面没说时按 sync）
    reset_assumed: bool = False   # True = 题面没说，类型是按默认取的
    inputs: list[tuple[str, int]] = field(default_factory=list)
    outputs: list[tuple[str, int]] = field(default_factory=list)
    abstain: str = ""

    @property
    def ok(self) -> bool:
        """能用于生成测试台：没有 abstain 且有输出端口。"""
        return not self.abstain and bool(self.outputs)

    @property
    def stim_width(self) -> int:
        """一拍激励被打包成多少 bit（所有输入 + 1 bit 复位）。"""
        return sum(w for _n, w in self.inputs) + (1 if self.reset else 0)

    @property
    def out_width(self) -> int:
        """一拍输出被打包成多少 bit。"""
        return sum(w for _n, w in self.outputs)


def _active_low(name: str) -> bool:
    """端口名以 n/_n/n_i/ni/_ni 结尾即为低有效。"""
    return bool(re.search(r"(n$|_n$|n_i$|ni$|_ni$)", name.lower()))


def split_ports(name: str, ports: list[tuple[str, int, str]],
                prompt: str = "") -> Ports:
    """把 `[(方向, 位宽, 名)]` 拆成 Ports；遇到无法驱动的端口就 abstain。

    判据来源与测试台都依赖这一份拆分结果，所以放在工具层，避免各处各拆一遍。
    """
    p = Ports(name=name or "TopModule")
    clocks = [n for d, _w, n in ports if d == "input" and CLOCK_RE.match(n)]
    if len(clocks) > 1:
        p.abstain = "多个时钟端口 %s" % clocks
        return p
    p.clock = clocks[0] if clocks else None
    resets = [n for d, _w, n in ports if d == "input" and n != p.clock and RESET_RE.match(n)]
    if p.clock and resets:
        p.reset = resets[0]
        p.reset_active = 0 if _active_low(p.reset) else 1
        stated = reset_kind(prompt)
        p.reset_kind = stated or "sync"      # 题面没说 → 按同步处理（见 Core 技能 Rule 5）
        p.reset_assumed = not stated
    for d, w, n in ports:
        if d == "inout":
            p.abstain = "inout 端口 %s 无法驱动" % n
            return p
        if d == "input" and n not in (p.clock, p.reset):
            p.inputs.append((n, w))
        elif d == "output":
            p.outputs.append((n, w))
    if not p.outputs:
        p.abstain = "没有输出端口"
    return p


# ------------------------------------------------------------- 端口表解析

_MODULE_RE = re.compile(r"module\s+(\w+)\s*(?:#\s*\([^)]*\)\s*)?\((.*?)\)\s*;", re.S)
_PORT_RE = re.compile(
    r"^\s*-\s*(input|output|inout)\s+([A-Za-z_]\w*)\s*,?"
    r"\s*(?:\(\s*(\d+)\s*(?:bits?|位)\s*\))?\s*$", re.M)


def reset_kind(prompt: str) -> str:
    """题面把复位写成 `async` 还是 `sync`（返回 "" 表示没说）。

    逐句判断："asynchron"/"synchron" 必须与 reset/clear 出现在同一句里，
    这样 "Synchronous HDLC framing" 不会被误读成复位契约；端口清单行先剔除，
    否则端口名里的 `reset` 会把后一句粘上来。"asynchron" 先测，因为
    "asynchronous" 里也含 "synchron"。
    """
    body = [ln for ln in (prompt or "").splitlines()
            if not re.match(r"\s*-\s*(input|output|inout)\b", ln, re.I)]
    text = " ".join(" ".join(body).split())
    for sentence in re.split(r"(?<=[.;!?])\s+", text):
        low = sentence.lower()
        if "reset" not in low and "clear" not in low:
            continue
        if "asynchron" in low:
            return "async"
        if "synchron" in low:
            return "sync"
    return ""


def ports_from_prompt(prompt: str) -> tuple[str | None, list[tuple[str, int, str]]]:
    """从题面恢复 (模块名, [(方向, 位宽, 名)])。

    首选题面的端口清单（`- input a (3 bits)` 这种行）；没有清单时，
    如果题面直接贴了一段 module 头（bug 修复/序列检测类常见），就从那段头里取。
    每题只调用一次，结果随参数往下传（见 main.solve 的 want）。
    """
    text = prompt or ""
    ports = [(d, int(w) if w else 1, n) for d, n, w in _PORT_RE.findall(text)]
    if not ports:
        if re.search(r"\bsequence\b|\bbug\b|fix the (?:bug|module)", text, re.I):
            m = re.search(r"module\s+(\w+)\s*\((.*?)\)\s*;", text, re.S)
            if m:
                for pm in re.finditer(r"\b(input|output|inout)\b\s*(?:reg\s+|wire\s+)?"
                                      r"(\[[^\]]+\])?\s*([A-Za-z_]\w*)", m.group(2)):
                    rng, width = pm.group(2), 1
                    if rng:
                        try:
                            lo, hi = rng.strip("[]").split(":")
                            width = abs(int(hi) - int(lo)) + 1
                        except ValueError:
                            width = 1
                    ports.append((pm.group(1), width, pm.group(3)))
                if ports:
                    return m.group(1), ports
        return None, []
    m = re.search(r"module\s+named\s+(\w+)", text)
    return (m.group(1) if m else "TopModule"), ports


def _ports(text: str) -> tuple[str | None, list[tuple[str, int, str]]]:
    """从一段 Verilog 源码里取 (模块名, 端口表)；注释先剔除。"""
    text = re.sub(r"//[^\n]*", "", text or "")
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    m = _MODULE_RE.search(text)
    if not m:
        return None, []
    ports, direction = [], None
    for decl in m.group(2).split(","):
        decl = decl.strip()
        if not decl:
            continue
        found = re.match(r"\b(input|output|inout)\b", decl)
        if found:
            direction = found.group(1)
        if direction is None:
            continue
        rng = re.search(r"\[\s*(\d+)\s*:\s*(\d+)\s*\]", decl)
        width = abs(int(rng.group(1)) - int(rng.group(2))) + 1 if rng else 1
        ports.append((direction, width, re.sub(r"\[[^\]]*\]", " ", decl).split()[-1]))
    return m.group(1), ports


# ------------------------------------------------------------------ 工具链

class RtlToolchain:
    """Vivado 命令行封装：lint（xvlog + xelab）与 simulate（xsim）。"""

    def __init__(self) -> None:
        """记录两条命令的路径；缺任何一个都记进 reason，调用方据此降级。"""
        self.xvlog = shutil.which("xvlog")
        self.xelab = shutil.which("xelab")
        missing = [n for n, p in (("xvlog", self.xvlog), ("xelab", self.xelab)) if not p]
        self.reason = "not on PATH: %s" % ", ".join(missing) if missing else ""

    @property
    def lint_available(self) -> bool:
        """能编译与详细描述（xvlog + xelab）。"""
        return bool(self.xvlog and self.xelab)

    @property
    def available(self) -> bool:
        """工具链是否可用（trace 的 env 事件用这个名字）。"""
        return self.lint_available

    def lint(self, source: str, top: str, timeout_s: float = 300.0) -> tuple[int, str]:
        """编译 + 详细描述。

        返回 (rc, 关键错误摘录)：0 通过 / 1 被拒 / -1 工具链不可用。日志只保留
        warning/error 行（见 `excerpt`），因为这份文本同时要进模型上下文。

        **WARNING 也算不通过**：工具链的警告往往指向真实的接口/位宽问题（隐式截断、
        端口未驱动、位宽不匹配），放过它们等于把缺陷带进仿真。警告文本同样进摘录，
        模型能据此定向修补。
        """
        if not self.lint_available:
            return -1, "xsim toolchain unavailable: %s" % self.reason
        work = tempfile.mkdtemp(prefix="agent_lint_", dir=_scratch())
        try:
            with open(os.path.join(work, "solution.sv"), "w", encoding="utf-8") as fh:
                fh.write(source)
            rc, out = _run([self.xvlog, "--sv", "solution.sv"], work, timeout_s)
            if rc != 0:
                return 1, excerpt(out)
            rc, out2 = _run([self.xelab, top, "-s", "dutsim", "-timescale", "1ps/1ps"],
                            work, timeout_s)
            log = (out or "") + "\n" + (out2 or "")
            if rc != 0:
                return 1, excerpt(log)
            # 编译通过但仍有**可处理的**警告：按失败处理，把警告交给模型。
            # 判据用 excerpt 之后的文本，这样环境类噪声（_NOISE 里那几条，每次编译都会出现）
            # 不会把每个设计都判成失败。
            text = excerpt(log)
            if text != "pass":
                return 1, text
            return 0, text
        finally:
            _cleanup(work)

    def simulate(self, dut_source: str, tb_source: str, timeout_s: float = 180.0,
                 aux: dict | None = None) -> SimVerdict:
        """跑一次 xsim，返回五值裁决（pass/fail/tb_error/dut_error/timeout/env）。

        `verdict.log` 已是关键行摘录（失配行 + warning/error），可直接进模型上下文。
        """
        return simulate(dut_source, tb_source, _scratch(), timeout_s=timeout_s,
                        aux=aux, keep_work=os.environ.get("AGENT_KEEP_WORK") == "1")


# ------------------------------------------------------------- xsim 运行器
#
# "设计写错 / 测试台坏 / 授权没签出 / 超时 / 通过" 需要不同的处理，所以不压成一个 bool。

MISMATCH_RE = re.compile(r"^Mismatches:\s+(\d+)\s+in\s+(\d+)\s+samples", re.M)
TB_TOP = "tb_selfcheck"
LICENSE_RE = re.compile("|".join((
    r"LICENSE_ERROR", r"cannot\s+check\s*out\s+(?:a\s+)?licen",
    r"check\s*out.*licen.*(?:fail|error|denied)",
    r"failed\s+to\s+(?:obtain|check\s*out).*licen",
    r"licen\w*\s+(?:unavailable|not\s+available|expired)",
    r"no\s+licen\w*\s+found", r"XSIM\s+43-3309")), re.I)


class SimVerdict:
    """kind: pass | fail | tb_error | dut_error | timeout | env | nobench."""

    def __init__(self, kind: str, mismatches: int | None = None,
                 samples: int | None = None, note: str = "", log: str = ""):
        self.kind, self.mismatches, self.samples = kind, mismatches, samples
        self.note, self.log = note, log

    @property
    def passed(self) -> bool:
        return self.kind == "pass"


def toolchain_available() -> tuple[bool, str]:
    missing = [n for n in ("xvlog", "xelab", "xsim") if not shutil.which(n)]
    return (False, "not on PATH: %s" % ", ".join(missing)) if missing else (True, "")


def simulate(dut_source: str, tb_source: str, scratch_dir: str,
            timeout_s: float = 180.0, aux: dict | None = None,
            keep_work: bool = False) -> SimVerdict:
    ok, reason = toolchain_available()
    if not ok:
        return SimVerdict("env", note="Vivado 不可用：%s" % reason)
    work = tempfile.mkdtemp(prefix="agent_sim_", dir=scratch_dir)
    try:
        for name, text in [("dut.sv", dut_source), ("tb.sv", tb_source)] + \
                [(k, v) for k, v in (aux or {}).items()]:
            with open(os.path.join(work, os.path.basename(name)), "w", encoding="utf-8") as fh:
                fh.write(text)
        slice_s = max(20.0, timeout_s / 3.0)

        rc, out1 = _run(["xvlog", "--sv", "dut.sv", "tb.sv"], work, slice_s)
        if rc != 0 or "ERROR:" in out1:
            dut = any("dut.sv" in ln for ln in out1.splitlines() if "ERROR:" in ln)
            tb = any("tb.sv" in ln for ln in out1.splitlines() if "ERROR:" in ln)
            kind = "dut_error" if dut and not tb else "tb_error"
            return SimVerdict(kind, note="DUT 编译失败" if kind == "dut_error"
                              else "测试台编译失败", log=_summarize(out1))
        rc, out2 = _run(["xelab", TB_TOP, "-s", "sim_snap", "-timescale", "1ps/1ps"],
                        work, slice_s)
        if rc != 0 or "ERROR:" in out2:
            return SimVerdict("tb_error", note="测试台详细描述失败",
                              log=_summarize(out1 + "\n" + out2))
        rc, out3 = _run(["xsim", "sim_snap", "-runall", "--nolog", "-sv_seed", "0"],
                        work, slice_s)
        full = "\n".join((out1, out2, out3))

        m = MISMATCH_RE.search(out3) or MISMATCH_RE.search(full)
        if m:
            n, total = int(m.group(1)), int(m.group(2))
            if total <= 0:
                return SimVerdict("fail", n, total, log=_summarize(out3),
                                  note="采样数为 0：激励没有真正跑起来")
            return SimVerdict("pass" if n == 0 else "fail", n, total, log=_summarize(out3))
        if "TIMEOUT" in out3 and "$finish" in tb_source:
            return SimVerdict("timeout", note="测试台看门狗超时（在等 DUT 的某个信号）",
                              log=_summarize(out3))
        line = next((ln.strip() for ln in full.splitlines() if LICENSE_RE.search(ln)), "")
        if line:
            return SimVerdict("env", note="xsim 未签出授权（%s）" % line[:160],
                              log=_summarize(full))
        if "$finish" not in tb_source:
            return SimVerdict("tb_error", note="测试台没有终止条件", log=_summarize(out3))
        return SimVerdict("env", note="xsim 跑完但没有裁决行（未走到比对结束）",
                          log=_summarize(full))
    finally:
        if not keep_work:
            shutil.rmtree(work, ignore_errors=True)


_SIM_KEEP = ("Mismatches:", "MISMATCH", "ERROR:", "TIMEOUT", "FAILED", "Failure",
             "CRITICAL WARNING:", "licen", "Licen")


def _summarize(log: str, budget: int = 1500) -> str:
    """xsim 日志摘要：只留判决行/错误/授权问题，没有命中就取最后 30 行。"""
    lines = [ln.rstrip() for ln in (log or "").splitlines()]
    keep = [ln for ln in lines if any(k in ln for k in _SIM_KEEP)] or lines[-30:]
    text = "\n".join(keep)
    return text if len(text) <= budget else text[:budget] + "\n... [truncated]"


# --------------------------------------------------------------- 接口守卫

def _diff_ports(want_name: str | None, want_ports: list, got_name: str | None,
                got_ports: list) -> tuple[list[str], list[str], list[str], bool]:
    """比对端口契约，返回 (硬问题, 方向冲突, 修复说明, 是否需要重写模块头)。

    方向冲突单独返回：题面端口清单是散文，常把 `output` 写成 `input`，照改会把好设计
    判成 L0，所以它只作为提示，既不算硬失败，也不触发头部重写。比较只做一次，
    `_check_interface`（判）与 `_rewrite_header`（修）共用这一份结果。
    """
    problems: list[str] = []
    soft: list[str] = []
    notes: list[str] = []
    structural = got_name != want_name
    if structural:
        problems.append("module name is '%s', must be '%s'" % (got_name, want_name))
        notes.append("module name %s -> %s" % (got_name, want_name))
    want = {n: (d, w) for d, w, n in want_ports}
    got = {n: (d, w) for d, w, n in got_ports}
    for name in want:
        if name not in got:
            problems.append("missing port '%s'" % name)
            notes.append("add port %s" % name)
            structural = True
    for name in got:
        if name not in want:
            problems.append("extra port '%s'" % name)
            notes.append("drop port %s" % name)
            structural = True
    for name in [n for n in want if n in got]:
        want_dir, want_w = want[name]
        got_dir, got_w = got[name]
        if want_w != got_w:
            problems.append("port '%s' is %d bits, must be %d" % (name, got_w, want_w))
            notes.append("fix width of %s" % name)
            structural = True
        if want_dir != got_dir:
            soft.append("port '%s' is %s, must be %s" % (name, got_dir, want_dir))
            notes.append("keep direction %s of %s" % (got_dir, name))
    return problems, soft, notes, structural


def _check_interface(source: str, interface: str, prompt: str = "",
                    want: tuple[str | None, list] | None = None,
                    strict_advisory: bool = False) -> tuple[int, str]:
    """接口检查：返回 (rc, 说明)，rc=1 表示仍有需要模型看一眼的问题（提示性质）。

    题面的端口清单是散文，可能本身就不完全符合规则，所以调用方只把它当警告用，
    真正的拦截交给 `lint`。

    `want` 是入口已经解析好的端口表；传进来就省掉每次尝试重扫题面。
    名字/端口/位宽的比对与 `_rewrite_header` 共用 `_diff_ports`，两者不会给出互相矛盾的
    结论；方向冲突只作提示（题面散文常把 output 写成 input）。仅供 `interface_guard` 调用。
    """
    want_name, want_ports = _ports(interface)
    advisory = False
    if want_name is None:
        want_name, want_ports = want if want is not None else ports_from_prompt(prompt)
        advisory = want_name is not None
    got_name, got_ports = _ports(source)
    if want_name is None:
        return 0, "题面里没有可用的端口表，跳过接口检查"
    if got_name is None:
        return 1, "no module declaration found in the generated code"

    problems, soft, _notes, _structural = _diff_ports(want_name, want_ports, got_name, got_ports)
    procedural = _procedural_ports(source)
    if procedural:
        return 1, ("port %s is assigned inside an always block but declared as a net - "
                   "declare it as `output reg <name>` (VRFC 10-1280); this is a one-line fix, "
                   "patch those lines instead of rewriting the module"
                   % "、".join("'%s'" % n for n in procedural))
    syntax = _header_syntax(source, want_ports)
    if syntax:
        return 1, ("header syntax: " + "; ".join(syntax) +
                   "\n只改端口列表的标点与重复声明。")
    if not problems:
        return (0, "interface ok") if not soft else (0, "⚠ 方向与题面冲突，按代码为准: "
                                                    + "; ".join(soft))
    if advisory:
        # 散文端口表里，"名字不一致"可能是题面措辞问题，只告警；但**位宽**是显式事实
        # （题面写 `a (3 bits)`），代码写成 1 位就是硬错误，必须回给模型修。
        widths = [p for p in problems if " bits, must be " in p]
        if widths:
            return 1, ("port width mismatch against the prompt's own port list: "
                       + "; ".join(widths) + " — declare the width in the header, one port per line")
        rest = [p for p in problems if p not in widths]
        if rest:
            # 散文端口表的名字/缺多端口差异：**第一次出现时拦截一次**（让模型按题面核对一遍），
            # 之后放行——题面措辞本身可能不准，反复拦截只会耗尽尝试次数。
            if strict_advisory:
                return 1, ("port mismatch against the prompt's port list (first occurrence: fix it, "
                           "then this check will not block again): " + "; ".join(rest + soft) +
                           FIRST_GUARD_MARK)
            return 0, "⚠ 与题面端口清单不符（题面为散文，未拦截）: " + "; ".join(rest + soft)
        return 0, ("⚠ 方向与题面冲突，按代码为准: " + "; ".join(soft)) if soft else "interface ok"
    return 1, "interface mismatch: " + "; ".join(problems + soft)


def _header_syntax(source: str, want_ports: list[tuple[str, int, str]]) -> list[str]:
    """头部级语法故障（多余逗号、ANSI 端口在模块体里被重复声明）。"""
    text = re.sub(r"//[^\n]*", "", source or "")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    m = _MODULE_RE.search(text)
    if not m:
        return []
    header = m.group(0)
    inner = header[header.index("(") + 1: header.rindex(")")]
    issues = []
    if re.search(r",\s*$", inner):
        issues.append("port list ends with a stray ',' - xvlog reports "
                      "`VRFC 10-4982 syntax error near ','`")
    if re.search(r"\b(input|output|inout)\b", inner):
        names = {n for _d, _w, n in want_ports}
        for line in text[m.end():].splitlines():
            if not re.match(r"^\s*(input|output|inout|wire|reg|logic)\b", line):
                continue
            # 只看"声明出来的名字"：切掉初始化表达式，避免把
            # `wire [3:0] d0 = q[3:0];` 右边出现的端口名当成重复声明。
            decl = line.split(";")[0].split("=")[0]
            ids = [x for x in re.findall(r"[A-Za-z_]\w*", decl)
                   if x not in ("input", "output", "inout", "wire", "reg", "logic",
                                "signed", "unsigned", "integer")]
            dup = [x for x in ids if x in names]
            if dup:
                issues.append("port '%s' is declared in the header and again in the body - "
                              "`VRFC 10-9336 redeclaration of ANSI port`" % dup[0])
                break
    return issues


def _reg_outputs(source: str) -> set[str]:
    """模块头里声明成 output reg/logic 的端口名。"""
    m = _MODULE_RE.search(re.sub(r"//[^\n]*", "", source or ""))
    if not m:
        return set()
    return {re.sub(r"\[[^\]]*\]", " ", d).split()[-1]
            for d in m.group(2).split(",")
            if re.match(r"\boutput\b", d.strip()) and re.search(r"\b(reg|logic)\b", d)}


def _rewrite_header(source: str, prompt: str, interface: str = "",
                 want: tuple[str | None, list] | None = None) -> tuple[str, str]:
    """只重写模块头（名字/端口/位宽/缺 reg），模块体一个字不动。

    端口名和位宽是机械信息，直接改；方向只在与散文冲突时保留代码里的写法
    （题面常把 output 写成 input，照改反而会把好设计变成 L0）。
    """
    want_name, want_ports = _ports(interface)
    if want_name is None:
        want_name, want_ports = want if want is not None else ports_from_prompt(prompt)
    got_name, got_ports = _ports(source)
    if not want_name or not want_ports or got_name is None:
        return source, ""

    _problems, _soft, notes, structural = _diff_ports(want_name, want_ports, got_name, got_ports)
    got = {n: (d, w) for d, w, n in got_ports}
    if not notes:
        # 端口名/位宽都对，但输出在 always 里被赋值却声明成 net：补一个 reg 就行。
        regs = _reg_outputs(source)
        proc = [n for n in _procedural_ports(source) if n not in regs]
        fixed = source
        for name in proc:
            fixed = re.sub(r"\boutput\b(\s*\[[^\]]*\])?\s*%s\b" % re.escape(name),
                           lambda m: "output reg" + (m.group(1) or "") + " " + name,
                           fixed, count=1)
        if fixed == source:
            return source, ""
        return fixed, "已补 reg：" + ", ".join(proc)
    if not structural:
        return source, "已修模块头：" + "; ".join(notes)

    m = _MODULE_RE.search(source)
    if not m:
        return source, ""
    regs = _reg_outputs(source)
    lines = []
    for direction, width, name in want_ports:
        if name in got:
            direction = got[name][0]
        rng = "" if width <= 1 else " [%d:0]" % (width - 1)
        qual = " reg" if direction == "output" and name in regs else ""
        lines.append("    %s%s%s %s" % (direction, qual, rng, name))
    header = "module %s (\n%s\n);" % (want_name, ",\n".join(lines))
    return source[:m.start()] + header + source[m.end():], "已修模块头：" + "; ".join(notes)


def _procedural_ports(source: str) -> list[str]:
    """在 always 块里被赋值、却声明成 net 的输出端口（VRFC 10-1280 的根因）。"""
    text = re.sub(r"//[^\n]*", "", source or "")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    m = _MODULE_RE.search(text)
    if not m:
        return []
    header = m.group(0)
    inner = header[header.index("(") + 1: header.rindex(")")]
    regs = set()
    nets = set()
    for decl in inner.split(","):
        d = decl.strip()
        if not d.startswith("output"):
            continue
        name = re.sub(r"\[[^\]]*\]", " ", d).split()[-1]
        (regs if re.search(r"\b(reg|logic)\b", d) else nets).add(name)
    if not nets:
        return []
    body = text[m.end():]
    driven = set()
    for blk in re.finditer(r"always\s*@\s*\([^)]*\)(.*?)(?=\balways\b|\bassign\b|\bendmodule\b)", body, re.S):
        for mm in re.finditer(r"\b([A-Za-z_]\w*)\s*(?:\[[^\]]*\])?\s*(?:<=|=)(?!=)", blk.group(1)):
            driven.add(mm.group(1))
    return sorted(nets & driven)


def ports_usable(name: str | None, ports: list[tuple[str, int, str]] | None,
                 prompt: str = "") -> bool:
    """端口表能不能拿去核对接口：有名字、有端口，且能拆出唯一时钟与至少一个输出。

    解析失败（题面没有端口清单、清单被截断、同一端口重复等）时返回 False。这种表只对
    生成测试台有用（那里另有 `Ports.abstain` 兜底），拿来做接口核对会把模型的注意力引到
    错误的端口名上，所以 `interface_guard` 直接跳过。
    """
    if not name or not ports:
        return False
    return split_ports(name, ports, prompt).ok


def interface_guard(source: str, prompt: str = "", interface: str = "",
                    want: tuple[str | None, list] | None = None,
                    strict_advisory: bool = False):
    """接口守卫：**先核对，不通过才改头，改完再核对一次**。

    流程：
        1. `_check_interface(source)` 通过 → 原样返回（一个字都不改）；
        2. 不通过 → `_rewrite_header()` 机械修（名字/端口/位宽/补 `reg`），再核对一次；
        3. 第二次核对仍不通过 → 返回 rc=1，调用方带着这条信息回到生成/补丁步骤（attempt+1）。

    返回 `(源码, rc, 检查说明, 修复说明)`。`rc=1` 的典型来源：`always` 里赋值的端口声明成
    net、头部语法（多余逗号、ANSI 端口重复声明）、以及提供了 interface.txt 且端口确实不符。
    端口表本身解析失败时整步跳过：返回 rc=0、检查说明为空串（调用方据此不写 check 痕迹）。
    修复说明为空串表示没有动模块头；非空表示改过，调用方据此写一条 repair trace。
    """
    want_name, want_ports = _ports(interface) or (None, [])
    if want_name is None:
        want_name, want_ports = want if want is not None else ports_from_prompt(prompt)
    if not ports_usable(want_name, want_ports, prompt):
        # 端口表本身都解析不出来，改头和核对都没有依据：原样放行，由 lint 兜底。
        return source, 0, "", ""

    rc, msg = _check_interface(source, interface, prompt, want,
                               strict_advisory=strict_advisory)
    if rc == 0:
        return source, 0, msg, ""          # 第一次核对就过，不动代码

    fixed, note = _rewrite_header(source, prompt, interface, want)
    if not note or fixed == source:
        return source, rc, msg, ""         # 没有可机械修的地方：把原问题交回调用方

    rc2, msg2 = _check_interface(fixed, interface, prompt, want)
    return fixed, rc2, msg2, note


# ------------------------------------------------------------- 测试台校验

def stub_dut(prompt: str, top: str | None = None,
             want: tuple[str | None, list] | None = None) -> str:
    """生成一个能编译的"全零桩"模块，用来验证测试台本身能跑。"""
    name, ports = want if want is not None else ports_from_prompt(prompt)
    name = top or name or "TopModule"
    decls = ["    %s%s %s" % (d, "" if w <= 1 else " [%d:0]" % (w - 1), n)
             for d, w, n in ports]
    drives = ["    assign %s = %s;" % (n, "1'b0" if w <= 1 else "%d'b0" % w)
              for d, w, n in ports if d == "output"]
    if not decls:
        return "module %s;\nendmodule\n" % name
    return "module %s (\n%s\n);\n%s\nendmodule\n" % (name, ",\n".join(decls),
                                                   "\n".join(drives))


def validate_testbench(tb_source: str, prompt: str, top: str,
                       timeout_s: float = 90.0, aux: dict | None = None,
                       want: tuple[str | None, list] | None = None):
    """拿全零桩跑一遍测试台：只确认"能跑、有采样"，不校验期望值本身。

    返回 (状态, 说明, 裁决)：状态为 "ok" / "tb_error" / "env"，裁决是底层
    `SimVerdict`（早期拒绝时为 None），调用方据此补一条 simulate trace。
    """
    if "Mismatches" not in tb_source:
        return "tb_error", "测试台缺少 `Mismatches: ... in ... samples` 打印行", None
    if top not in tb_source:
        return "tb_error", "测试台没有例化被测模块 %s" % top, None
    verdict = simulate(stub_dut(prompt, top, want), tb_source, _scratch(),
                             timeout_s=timeout_s, aux=aux)
    if verdict.kind == "env":
        return "env", verdict.note or verdict.log[:600], verdict
    if verdict.kind in ("tb_error", "timeout"):
        return ("tb_error", (verdict.note or verdict.kind) + "\n" + (verdict.log or "")[:1000],
                verdict)
    if verdict.samples and verdict.samples > 0:
        return ("ok", "可运行：stub 下 %s/%s 失配（预期非零）" % (verdict.mismatches,
                                                                verdict.samples), verdict)
    return "tb_error", "没有产生有效采样（samples=0）", verdict




def bit_order(prompt: str) -> str | None:
    """题面声明的串行位序：`lsb` / `msb` / None。"""
    t = (prompt or "").lower()
    # 允许连字符/空格的各种写法：`least significant bit first`、`least-significant-bit first`、
    # `lsb-first`、`LSB first`、`most-significant bit is shifted in first` 等。
    g = r"[-\s]*"
    if re.search(r"least" + g + r"significant" + g + r"bit" + g +
                 r"(?:is" + g + r")?(?:sent|transmitted|shifted" + g + r"in" + g + r")?" + g + r"first", t):
        return "lsb"
    if re.search(r"(?:^|[^a-z])lsb" + g + r"first", t):
        return "lsb"
    if re.search(r"most" + g + r"significant" + g + r"bit" + g +
                 r"(?:is" + g + r")?(?:sent|transmitted|shifted" + g + r"in" + g + r")?" + g + r"first", t):
        return "msb"
    if re.search(r"(?:^|[^a-z])msb" + g + r"first", t):
        return "msb"
    return None


def shift_forms(source: str) -> list[dict]:
    """代码里的移位拼接：方向、寄存器、切片是否与方向自洽。

    合法只有两种（`W` 为寄存器位宽）：
      * 新比特进 MSB：`{in, r[W-2:0]}`  → 方向 right
      * 新比特进 LSB：`{r[W-1:1], in}`  → 方向 left
    `{in, r[W-1:1]}`、`{in, r[W-3:0]}`、`{r[W-1:1], in}` 以外的切片都算错位。
    """
    text = source or ""
    width: dict[str, int] = {}
    for m in re.finditer(r"\breg\b\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]\s*([A-Za-z_]\w*)", text):
        width[m.group(3)] = abs(int(m.group(1)) - int(m.group(2))) + 1
    out = []
    for m in re.finditer(r"\{\s*([^{}]+?)\s*\}", text):
        parts = [x.strip() for x in m.group(1).split(",")]
        if len(parts) != 2:
            continue
        a, b = parts
        ma = re.fullmatch(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]", a)
        mb = re.fullmatch(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]", b)
        if bool(ma) == bool(mb):
            continue                       # 两边都是切片或都不是：不是"新比特 + 寄存器切片"的形态
        reg = (ma or mb).group(1)
        w = width.get(reg)
        hi, lo = int((ma or mb).group(2)), int((ma or mb).group(3))
        new_first = ma is not None         # 切片在前 = 新比特在后 = left
        direction = "left" if new_first else "right"
        # right = 新比特进 MSB，切片应为 [W-1:1]；left = 新比特进 LSB，切片应为 [W-2:0]。
        # 其它切片（如 {in, r[W-2:0]}）不是移位，而是"覆盖最高位、其余原地不动"。
        ok = (w is not None and ((direction == "right" and hi == w - 1 and lo == 1)
                                 or (direction == "left" and hi == w - 2 and lo == 0)))
        out.append({"dir": direction, "reg": reg, "width": w, "slice": "%d:%d" % (hi, lo),
                    "ok": ok, "expr": m.group(0)})
    return out


def shift_guard(source: str, order: str) -> tuple[str, list[str]]:
    """按位序机械改写载荷移位（`shift_guard` 的修复动作，允许改写代码）。

    `order="lsb"` → 右移 `{in, r[W-1:1]}`；`order="msb"` → 左移 `{r[W-2:0], in}`。
    不是移位的写法（`{in, r[W-2:0]}`：覆盖最高位、其余原地不动）也一并改成正确形式。
    只动拼接表达式本身，其余代码一字不改。
    """
    text = source or ""
    width: dict[str, int] = {}
    for m in re.finditer(r"\breg\b\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]\s*([A-Za-z_]\w*)", text):
        width[m.group(3)] = abs(int(m.group(1)) - int(m.group(2))) + 1
    notes: list[str] = []

    def repl(m):
        parts = [x.strip() for x in m.group(1).split(",")]
        if len(parts) != 2:
            return m.group(0)
        a, b = parts
        ma = re.fullmatch(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]", a)
        mb = re.fullmatch(r"([A-Za-z_]\w*)\s*\[\s*(\d+)\s*:\s*(\d+)\s*\]", b)
        if bool(ma) == bool(mb):
            return m.group(0)
        reg = (ma or mb).group(1)
        w = width.get(reg)
        if not w:
            return m.group(0)
        new = b if ma else a
        want = ("{%s, %s[%d:1]}" % (new, reg, w - 1)) if order == "lsb" else (
            "{%s[%d:0], %s}" % (reg, w - 2, new))
        if m.group(0).replace(" ", "") == want.replace(" ", ""):
            return m.group(0)
        notes.append("%s -> %s" % (m.group(0), want))
        return want

    fixed = re.sub(r"\{\s*([^{}]+?)\s*\}", repl, text)
    return fixed, notes


def case_arms(source: str) -> dict[str, str]:
    """把 `case (state)` / `case (next)` 的每个分支文本抽出来：label -> 分支代码。

    只用于"代码是否实现了状态表"这类机械比对；多个 case 块合并，同名分支拼接。
    """
    text = re.sub(r"//[^\n]*", "", source or "")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    out: dict[str, str] = {}
    for m in re.finditer(r"case\s*\(\s*\w+\s*\)(.*?)endcase", text, re.S):
        body = m.group(1)
        parts = re.split(r"(?m)^\s*(?:4'd\d+|[A-Za-z_]\w*)\s*:\s*", body)
        labels = re.findall(r"(?m)^\s*(?:4'd\d+|([A-Za-z_]\w*))\s*:\s*", body)
        for i, lbl in enumerate(labels):
            if not lbl or lbl in ("default",):
                continue
            chunk = parts[i + 1] if i + 1 < len(parts) else ""
            out[lbl] = (out.get(lbl, "") + " " + chunk).strip()
    return out


# ------------------------------------------------------- 模型可调用的工具 schema

#: 补丁工具：模型用 tool_call 直接给出替换对，省掉在提示词里教它文本格式。
DIFFPATCH = {"type": "function", "function": {
    "name": "diffpatch",
    "description": ("Apply minimal edits to the current module. Each edit is a pair of literal "
                    "snippets: `search` must match the current code byte for byte (leading "
                    "whitespace is tolerated), `replace` is what it becomes. Give only the lines "
                    "that must change; never resend the whole file unless most of it is wrong."),
    "parameters": {"type": "object", "properties": {
        "edits": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "search": {"type": "string", "description": "existing lines, copied exactly"},
                "replace": {"type": "string", "description": "replacement lines"}},
            "required": ["search", "replace"], "additionalProperties": False}},
        "note": {"type": "string", "description": "one line: which defect this fixes"}},
        "required": ["edits"], "additionalProperties": False}}}

#: 技能加载工具：两个 loader 共用同一份 schema 与同一套落地逻辑
#:   loader="workflow" → 控制流按 parse 命中 + 关键词命中调用（模型不参与）
#:   loader="llm"      → 模型在正式循环开始前调用一次，直接给出技能名数组
LOAD_SKILL = {"type": "function", "function": {
    "name": "load_skill",
    "description": ("Load one or more skills by name. Pass every skill you need in a single "
                    "call: `skills` is an array of exact skill names. Decide fast - this is a "
                    "routing decision, not an analysis."),
    "parameters": {"type": "object", "properties": {
        "skills": {"type": "array", "items": {"type": "string"},
                   "description": "skill names to load (exact names from the catalog)"},
        "note": {"type": "string", "description": "one line: why these skills"}},
        "required": ["skills"], "additionalProperties": False}}}

#: 唯一暴露给模型的工具：补丁（技能与参考文件在正式循环前一次性注入，运行时没有加载工具）
TOOL_SCHEMAS = {"diffpatch": DIFFPATCH, "load_skill": LOAD_SKILL}


def schemas(*names: str) -> list[dict]:
    """按名字取出一组 tool schema（未知名字忽略）。"""
    return [TOOL_SCHEMAS[n] for n in names if n in TOOL_SCHEMAS]


def diffpatch_tool(args: dict, code: str) -> tuple[bool, str, str]:
    """执行模型发来的 diffpatch 调用：{"edits": [{"search", "replace"}, ...]}。

    返回 (是否成功, 新代码, 说明)；与文本补丁共用同一套定位逻辑。
    """
    edits = args.get("edits") if isinstance(args, dict) else None
    if not isinstance(edits, list) or not edits:
        return False, code, "diffpatch 需要非空的 edits 数组"
    blocks = []
    for e in edits:
        if not isinstance(e, dict):
            return False, code, "每个 edit 必须是对象"
        search = e.get("search", e.get("old", e.get("before")))
        replace = e.get("replace", e.get("new", e.get("after")))
        if not isinstance(search, str) or not isinstance(replace, str) or not search.strip():
            return False, code, "edit 需要 search/replace 两个字符串（也接受 old/new）"
        blocks.append("<<<<<<< SEARCH\n%s\n=======\n%s\n>>>>>>> REPLACE" % (search, replace))
    ok, new, note = diffpatch_apply(code, "\n".join(blocks))
    return ok, (new if ok else code), note


# ------------------------------------------------------------------- 补丁

DIFFPATCH_RE = re.compile(
    r"^[ \t]*<{5,}\s*SEARCH[^\n]*\n(.*?)\n[ \t]*={5,}[ \t]*\n(.*?)\n[ \t]*>{5,}[ \t]*REPLACE[^\n]*$",
    re.S | re.M)


def count_diffpatch_blocks(text: str) -> int:
    """回复里 SEARCH/REPLACE 补丁块的个数（diffpatch）。"""
    return len(DIFFPATCH_RE.findall(text or ""))


def has_diffpatch(text: str) -> bool:
    """回复里是否带 SEARCH/REPLACE 补丁块（diffpatch）。"""
    return bool(DIFFPATCH_RE.search(text or ""))


def diffpatch_apply(original: str, patch_text: str) -> tuple[bool, str, str]:
    """把补丁打进原文；返回 (是否应用, 结果代码, 说明)。

    多个块按顺序应用；某块定位失败时该块跳过，说明里指出哪几块没落上。
    """
    original = (original or "").replace("\r\n", "\n")
    blocks = DIFFPATCH_RE.findall((patch_text or "").replace("\r\n", "\n"))
    if not blocks:
        return False, original, "没有 SEARCH/REPLACE 块"

    code, applied, missed = original, 0, []
    for i, (search, replace) in enumerate(blocks, 1):
        new = _apply_one(code, search, replace)
        if new is None:
            missed.append(i)
            continue
        code, applied = new, applied + 1
    if original.endswith("\n") and not code.endswith("\n"):
        code += "\n"
    if not applied:
        return False, original, "%d 个块都没定位到（SEARCH 必须与当前代码逐字一致）" % len(blocks)
    note = "已应用 %d/%d 块" % (applied, len(blocks))
    if missed:
        note += "；第 %s 块没定位到，只需重给这几块" % missed
    return True, code, note


def _apply_one(code: str, search: str, replace: str) -> str | None:
    """打一个补丁块：先逐字替换，失败再按"忽略行首空白"匹配一次。"""
    if search and search in code:
        return code.replace(search, replace, 1)
    lines = code.splitlines()
    keys = [ln.strip() for ln in search.strip().splitlines() if ln.strip()]
    if not keys:
        return None
    for i in range(len(lines)):
        idx = [k for k in range(i, len(lines)) if lines[k].strip()][:len(keys)]
        if len(idx) < len(keys):
            break
        if [lines[k].strip() for k in idx] != keys:
            continue
        start, end = idx[0], idx[-1]
        base = re.match(r"^\s*", lines[start]).group(0)
        raw = replace.splitlines()
        first = next((ln for ln in raw if ln.strip()), "")
        rep = re.match(r"^\s*", first).group(0)
        out = []
        for ln in raw:
            if not ln.strip():
                out.append("")
                continue
            indent = re.match(r"^\s*", ln).group(0)
            out.append(base + (indent[len(rep):] if indent.startswith(rep) else indent)
                       + ln[len(indent):])
        return "\n".join(lines[:start] + out + lines[end + 1:])
    return None


# ------------------------------------------------------------------- 辅助

#: 与设计无关的环境噪声行（不是 RTL 的 warning），不写进 trace / 上下文
#: `_check_interface` 在"散文端口表不符且本次拦截"时附在说明末尾的标记，
#: 调用方据此把"已经拦过一次"记到 trace 上（同一题只拦第一次）。
FIRST_GUARD_MARK = " [first-guard]"

_NOISE = ("environment variables have been detected", "XSIM 43-3431")


def excerpt(log: str, limit: int = 2000) -> str:
    """日志摘要：只留 warning/error/失配行，永不记录 INFO；没有就返回 "pass"。

    工具链的返回值就是这份文本——它同时要进模型上下文，所以不保留完整日志。
    """
    lines = [ln.rstrip() for ln in (log or "").splitlines()]
    keep = [ln for ln in lines
            if ("ERROR:" in ln or "error:" in ln or "WARNING:" in ln or "warning:" in ln
                or "FATAL" in ln or "TIMEOUT" in ln
                or ln.startswith("MISMATCH") or "Mismatches:" in ln)
            and not any(noise in ln for noise in _NOISE)]
    if not keep:
        return "pass"
    text = "\n".join(keep)
    return text if len(text) <= limit else text[:limit] + "\n... [truncated]"


def _run(cmd: list[str], cwd: str, timeout_s: float) -> tuple[int, str]:
    """跑一个子进程（独立进程组，超时连同子进程一起杀）。"""
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                errors="replace", start_new_session=True)
    except OSError as exc:
        return -1, "[agent] could not launch %s: %s" % (cmd[0], exc)
    try:
        out, _ = proc.communicate(timeout=timeout_s)
        return proc.returncode, out
    except subprocess.TimeoutExpired:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            pass
        try:
            out, _ = proc.communicate(timeout=5)
        except Exception:
            out = ""
        return 124, (out or "") + "\n[agent] %s timed out after %.0fs" % (cmd[0], timeout_s)


def _cleanup(work: str) -> None:
    """删除临时工作目录（AGENT_KEEP_WORK=1 时保留现场）。"""
    if os.environ.get("AGENT_KEEP_WORK") != "1":
        shutil.rmtree(work, ignore_errors=True)


def _scratch() -> str:
    """临时目录：AGENT_TMP / EDA_TMP / /tmp。"""
    return os.environ.get("AGENT_TMP") or os.environ.get("EDA_TMP") or "/tmp"
