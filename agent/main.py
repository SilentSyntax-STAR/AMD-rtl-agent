"""Task flow: prepare -> load skills (once) -> DUT loop, with the judge thread alongside.

    prompt --+-- env/ports/parse --+-- workflow load_skill --+
              |                    +-- model load_skill    --+-- merge -> injected once
              |                    +-- judge thread: deterministic benches from the prompt
              +-- DUT loop: generate (first version) -> (shift_guard) -> interface -> lint -> xsim
                            `-> repair (diffpatch only) -> (shift_guard) -> interface -> lint -> xsim

Skills (bodies + their reference files) enter the context once, before the loop; there is
no skill tool at runtime. The DUT and the verification side never read each other's
output; only the main thread runs xsim and decides. Criteria come only from the prompt
itself (judge.py); the optional state table (spec) is a DUT-side contract and is never
passed to the judge.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import sys
import threading
import time

from . import judge, replay_tb, skills as skills_mod, tools
from .promptkit import PromptKit
from .llm import LLM, extract_code
from .runtime import LEVELS, Bench, Best, Budget, Trace
from .tools import SimVerdict

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PROMPT_DIR = os.path.join(HERE, "prompts")
SKILL_DIR = os.environ.get("AGENT_SKILL_DIR") or os.path.join(ROOT, "skill")

DEADLINE_S = float(os.environ.get("AGENT_DEADLINE_S", "900"))
CAP_S = float(os.environ.get("AGENT_DEADLINE_CAP_S", "900"))
RESERVE_S = float(os.environ.get("AGENT_RESERVE_S", "60"))
#: 守护线程阈值：剩余 GUARD_HARD_STOP 秒就强制交付；GUARD_SOFT_STOP 秒时置 stop
GUARD_HARD_STOP = 2.0
GUARD_SOFT_STOP = 10.0
DUT_TIMEOUT = float(os.environ.get("AGENT_DUT_TIMEOUT", "420"))
SIM_TIMEOUT = float(os.environ.get("AGENT_SIM_TIMEOUT", "240"))
#: DUT 大循环：大轮次（仿真失败算一轮）与每轮内的小尝试（生成/补丁 + 接口 + 编译）
ROUNDS = int(os.environ.get("AGENT_ROUNDS", "3"))
ATTEMPTS = int(os.environ.get("AGENT_ATTEMPTS", "5"))
USE_SPEC = os.environ.get("AGENT_SPEC", "1") == "1"
SKILL_REFS_LAZY = os.environ.get("AGENT_SKILL_REFS_LAZY", "0") == "1"  # 参考文件默认直接进上下文
USE_LLM_SKILL = os.environ.get("AGENT_LLM_SKILL", "1") == "1"       # 模型点名技能
TEMP_FIRST = float(os.environ.get("AGENT_TEMP_FIRST", "0.0"))

#: 题面结构化（解析/渲染/spec 状态表）统一入口
KIT = PromptKit()

#: 交付只允许发生一次（异常路径 / 守护线程 / 正常结束三条路）
_DELIVERED = threading.Event()


# ---------------------------------------------------------------------- main

def main(argv: list[str] | None = None) -> int:
    """单题入口：读题 → 建 trace/best/budget → 交给 solve，最后保证 solution.v 一定存在。"""
    ap = argparse.ArgumentParser(description="RTL agent")
    ap.add_argument("--input", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--top", default=os.environ.get("RTL_TOP", ""))
    args = ap.parse_args(argv)

    os.makedirs(args.output, exist_ok=True)
    solution = os.path.join(args.output, "solution.v")
    trace = Trace(os.path.join(args.output, "trace.jsonl"))
    best = Best(solution, trace)
    started = time.monotonic()
    _install_signals(best, trace, solution, started)
    try:
        prompt, interface = _read_task(args.input)
        llm = LLM()
        want = tools.ports_from_prompt(prompt)      # 每题只解析一次
        top = args.top or _top(interface, prompt, want)
        skills = skills_mod.load_skills(SKILL_DIR)
        trace.write(tool="agent", event="start",
                    excerpt="top=%s skills=%d deadline=%.0fs" % (top, len(skills), DEADLINE_S))
        budget = Budget(max(60.0, min(DEADLINE_S, CAP_S) - RESERVE_S))
        _guard(budget, best, trace, solution, started)
        code = solve(llm, trace, best, budget, prompt, interface, top, skills, want)
        if not best.code:
            best.offer(code, 1, "draft")
    except BaseException as exc:                              # noqa: BLE001
        # 任何异常都不能把已经拿到的最好答案弄丢：先记日志，再走统一的交付路径。
        trace.write(tool="agent", rc=1, event="error",
                    excerpt="%s: %s" % (type(exc).__name__, exc))
        print("agent: %s: %s" % (type(exc).__name__, exc), file=sys.stderr)
        if os.environ.get("AGENT_DEBUG"):
            import traceback
            traceback.print_exc()
    finally:
        _deliver(best, trace, solution, started, note="finish")
    return 0


# ------------------------------------------------------------------ trace 辅助

def _parse_excerpt(kind: str, data: dict) -> str:
    """解析结果的摘要：按类型给出最关键的两个量，不贴原始 JSON。"""
    if kind == "kmap":
        return "%d 行 x %d 列，变量 %s/%s" % (
            len(data.get("rows") or []), len(data.get("cols") or []),
            "".join(data.get("row_vars") or []), "".join(data.get("col_vars") or []))
    if kind == "table":
        rows = data.get("rows") or []
        return "%d 行，输入 %s，输出 %s" % (
            len(rows), data.get("inputs"), data.get("outputs"))
    if kind == "waveform":
        return "%d 行，信号 %s，时钟 %s" % (
            len(data.get("rows") or []), data.get("signals"), data.get("clock"))
    if kind == "fsm":
        return "%d 个状态，%d 条转移，复位 %s" % (
            len(data.get("states") or []), len(data.get("transitions") or []),
            data.get("reset_state"))
    return kind


def solve(llm, trace: Trace, best: Best, budget: Budget, prompt: str,
          interface: str, top: str, skills: list, want: tuple) -> str:
    """主流程：env → ports → parse → 技能加载（workflow+llm 合并）→（判据线程 ∥）DUT 大循环。"""
    rtl = tools.RtlToolchain()
    trace.write(tool="env", vivado_available=rtl.available, reason=rtl.reason or None)

    ports = tools.split_ports(top, want[1], prompt)
    if ports.ok:
        extra = {"reset_fallback": True} if ports.reset_assumed else {}
        trace.write(tool="ports", event="hit", clock=ports.clock, reset=ports.reset,
                    reset_type=ports.reset_kind or None,
                    inputs=[n for n, _w in ports.inputs],
                    outputs=[n for n, _w in ports.outputs],
                    excerpt="%d in / %d out" % (len(ports.inputs), len(ports.outputs)),
                    **extra)
    else:
        trace.write(tool="ports", rc=1, event="fail", clock=None, reset=None,
                    reset_type=None, inputs=None, outputs=None, excerpt=ports.abstain)

    parsed = KIT.parse(prompt, ports)
    kinds = {kind for kind, _data in parsed}
    for kind, data in parsed:
        trace.write(tool="parse", parser=kind, excerpt=_parse_excerpt(kind, data))
    kw_names, kw_unknown = skills_mod.load_skill(
        skills, [s.name for s in skills_mod.route(skills, prompt, kinds)], loader="workflow")
    trace.write(tool="load_skill", loader="workflow", skills=kw_names,
                unknown=kw_unknown or None,
                excerpt="工作流按 parse/关键词加载 %d 条技能" % len(kw_names))

    base = _task_block(prompt, interface, top)
    # 题面结构化解析只渲染一次：首版提示词与修复提示词共用这一份（大表格渲染不便宜）。
    parsed_text = ("\n\n" + KIT.render(parsed)) if parsed else ""
    if parsed_text:
        base += parsed_text

    # 技能只在正式循环开始之前加载一次：关键词路由 + 模型点名，按优先级合并，
    # 正文与参考文件一起进上下文；此后（含修复轮）不再有加载动作。
    llm_names = _load_skill_llm(llm, trace, budget, prompt, skills) if USE_LLM_SKILL else []
    names = skills_mod.trim(skills, skills_mod.select(skills, prompt, kinds, llm_names))
    system = _system("system_dut.md", skills_mod.context(skills, names, lazy=False))
    trace.write(tool="skills", names=names,
                from_workflow=len(kw_names), from_llm=len(llm_names),
                excerpt="注入 %d 条（workflow %d，llm %d）" % (len(names), len(kw_names), len(llm_names)))

    # 判据线程先起来，与技能加载、DUT 生成并行；第一次仿真前才 join。
    box: dict = {}
    thread = None
    if parsed:
        thread = threading.Thread(target=_criteria, name="verify", daemon=True,
                                  args=(trace, budget, prompt, ports, parsed, want, box))
        thread.start()

    spec_table, spec_issues = {}, []
    if USE_SPEC and KIT.looks_like_fsm(prompt):
        spec_table, spec_issues = _spec_stage(
            llm, trace, budget, prompt, system,
            [{"role": "system", "content": system},
             {"role": "user", "content": base}], ports)

    code = _generation_loop(llm, trace, best, budget, prompt, interface, top, want,
                            skills, names, ports, system, base, parsed_text,
                            spec_table, spec_issues, thread, box)
    if not best.code:
        best.offer(code, 1, "draft")
    return code


def _generate_once(llm, trace: Trace, budget: Budget, system: str, user: str) -> str:
    """正式生成的第一版：整份模块。工具已关闭，模型无法再加载资源。"""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    res = _chat(llm, trace, budget, "dut", messages, DUT_TIMEOUT,
                temperature=TEMP_FIRST, full=True)
    if res is None:
        return ""
    return _first_version(res.text or "")


def _generation_loop(llm, trace: Trace, best: Best, budget: Budget, prompt: str,
                     interface: str, top: str, want, skills: list, names: list,
                     ports, system: str, base: str, parsed_text: str,
                     spec_table, spec_issues, thread, box) -> str:
    """DUT 大循环：从这里开始 trace 才带 round，循环外的事件一律不记。

    第一版整份生成，之后一律在上一版基础上打补丁（不重画）。每轮最多 ATTEMPTS 次小尝试
    （生成/补丁 → 接口 → 编译），连续 ATTEMPTS 次仍过不了编译就收工；仿真失败把大轮次
    +1，最多 ROUNDS 轮。
    """
    trace.round = 1
    user = base
    if spec_table and not spec_issues:
        user = user + KIT.WITH_TABLE % json.dumps(spec_table, ensure_ascii=False, indent=1)
    elif spec_table:
        user = user + KIT.WITH_TABLE_ISSUES % (
            json.dumps(spec_table, ensure_ascii=False, indent=1),
            "\n".join("- " + i for i in spec_issues[:6]))

    code = ""
    feedback, summary = "", ""
    benches = None
    round_no = 1
    while round_no <= ROUNDS:
        if budget.left() < 45:
            trace.round = 0
            trace.write(tool="agent", event="stop", excerpt="预算不足，停止生成循环")
            break
        attempts = 0
        advanced = False
        while attempts < ATTEMPTS:
            if budget.left() < 45:
                break
            attempts += 1
            # ---- 7.1 生成（仅第一版）或打补丁 ----
            if not code:
                new = _generate_once(llm, trace, budget, system, user)
            else:
                new = _repair(llm, trace, budget, prompt, interface, top, skills, names,
                              code, feedback, summary, want, parsed_text)
            if not new:
                trace.write(tool="agent", event="no_output",
                            excerpt="第 %d 轮第 %d 次：没有可用代码" % (round_no, attempts))
                continue
            if new != code:
                code = new
                best.offer(code, 1, "extracted")
            # ---- 7.1b shift_guard：按题面位序机械修正载荷移位写法 ----
            # 这是唯一允许的机械修复：它是纯语法改写（方向/切片），不替模型做设计决策。
            order = tools.bit_order(prompt)
            if order and code:
                fixed_shift, shift_notes = tools.shift_guard(code, order)
                if shift_notes and fixed_shift != code:
                    code = fixed_shift
                    best.offer(code, 1, "shift-guard")
                    trace.write(tool="shift_guard", rc=0, event="repair", order=order,
                                count=len(shift_notes), attempt=attempts,
                                excerpt="按 %s-first 改写 %d 处：%s" % (
                                    order.upper(), len(shift_notes), "; ".join(shift_notes[:3])))

            # ---- 7.2 接口守卫 ----
            fixed, rc_g, msg, note = _interface_guard(trace, code, prompt, interface,
                                                      want, attempts)
            if note and fixed != code:
                trace.write(tool="interface_guard", event="repair", attempt=attempts,
                            excerpt=note[:200])
            if msg:
                trace.write(tool="interface_guard", rc=rc_g, event="check",
                            attempt=attempts, excerpt=msg[:300])
            code = fixed
            if rc_g != 0:
                feedback = "## 接口检查未通过\n\n" + (msg or "")[:800]
                summary = "接口检查未通过"
                continue
            # ---- 7.3 编译 ----
            started = time.monotonic()
            rc, log = tools.RtlToolchain().lint(code, top, timeout_s=_lint_timeout(budget))
            trace.write(tool="lint", rc=rc, attempt=attempts,
                        result="pass" if rc == 0 else "fail",
                        elapsed_s=round(time.monotonic() - started, 1), excerpt=log)
            if rc < 0:
                trace.write(tool="agent", rc=1, event="error",
                            excerpt="Vivado 不可用，按 L0 交付")
                return code
            if rc != 0:
                # 编译不过，或编译通过但带 WARNING（见 tools.lint）：两种都按失败处理，
                # 摘录里同时含 ERROR 与 WARNING 行，模型据此定向修补。
                n_err = (log or "").count("ERROR:")
                n_warn = (log or "").count("WARNING:")
                head = "## 编译失败" if n_err else "## 编译通过但有警告（按失败处理）"
                feedback = head + "\n\n```\n" + (log or "")[:1500] + "\n```"
                summary = ("编译失败：%d 处 ERROR" % n_err) if n_err else (
                    "编译带 %d 处 WARNING（需清除）" % n_warn)
                continue
            # 表通过校验时，代码必须按表实现（只查"表有条件、代码无条件"这一方向）。
            if spec_table and not spec_issues:
                diff = _spec_mismatch(code, spec_table)
                if diff:
                    trace.write(tool="spec", rc=1, event="code_check", attempt=attempts,
                                excerpt=("；".join(diff))[:300])
                    feedback = ("## 实现与状态表不一致\n\n" +
                                "\n".join("- " + d for d in diff[:6]) +
                                "\n\n按表把该状态的分支写出来（该状态必须在这些输入上分叉），"
                                "不要用常量次态。")
                    summary = "代码与状态表不一致：%d 处" % len(diff)
                    continue
            best.offer(code, 2, "lint")
            # ---- 7.4 仿真（第一次才 join 判据线程）----
            if benches is None:
                if thread is not None and thread.is_alive():
                    thread.join(timeout=max(5.0, budget.left()))
                    if thread.is_alive():
                        trace.write(tool="judge", rc=1, event="construct", result="fail",
                                    excerpt="判据线程未在预算内结束")
                benches = list(box.get("benches") or [])
            if not benches:
                best.offer(code, 2, "accept-l1")      # L1 已达成：交付等级不能低于它
                trace.write(tool="agent", event="accept", level="L1",
                            excerpt="没有 judge 判据")
                return code
            ok, bench, verdict = _verify(code, benches, budget, trace)
            if ok:
                trace.write(tool="agent", event="accept", level="L2", excerpt="判据全部通过")
                best.offer(code, 3, "sim")
                return code
            if verdict.kind == "nobench":
                best.offer(code, 2, "accept-l1")      # 同上：有编译通过就该是 L1
                trace.write(tool="agent", event="accept", level="L1",
                            excerpt="判据全部失效，未做成一次仿真")
                return code
            if bench is None:
                trace.round = 0
                trace.write(tool="agent", event="stop", excerpt="预算不足，停止仿真")
                return code
            best.offer(code, 1, "sim", mismatches=verdict.mismatches)
            feedback = _evidence(bench, verdict, ports)
            summary = "%s 个失配 / %s 个采样（判据 %s）" % (
                verdict.mismatches, verdict.samples, bench.kind)
            round_no += 1
            trace.next_round()
            advanced = True
            break
        if not advanced:
            break
    trace.write(tool="agent", event="stop",
                excerpt="生成循环用尽（%d 轮 × %d 次）" % (ROUNDS, ATTEMPTS))
    return code


def _load_skill_llm(llm, trace: Trace, budget: Budget, prompt: str,
                    skills: list) -> list[str]:
    """loader=llm：让模型调用 `load_skill` 工具，一次给出它要加载的技能名数组。

    输入只有：原始题面 + 技能清单（名称 + 一句话简介）+ 一段简短系统提示词。
    模型侧的工具与 workflow 侧共用同一份 schema 和同一个落地函数（`skills.load_skill`）。
    """
    if budget.left() < 60 or not skills:
        return []
    pack = "\n".join("- %s — %s" % (s.name, (s.description or "").strip().splitlines()[0]
                                    if s.description else "")
                     for s in skills)
    user = "## 题面\n\n%s\n\n## 技能清单\n\n%s" % (prompt.strip()[:6000], pack)
    started = time.monotonic()
    res = _chat(llm, trace, budget, "skill", [
        {"role": "system", "content": _system("skill_select.md")},
        {"role": "user", "content": user},
    ], cap=min(120.0, max(20.0, budget.left() - 60)),
        tools_=tools.schemas("load_skill"), full=True)

    raw: list[str] = []
    if res is not None:
        for call in res.tool_calls or []:
            fn = call.get("function") or {}
            if fn.get("name") != "load_skill":
                continue
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except ValueError:
                args = {}
            items = (args or {}).get("skills") if isinstance(args, dict) else None
            if isinstance(items, str):
                items = [items]
            for it in items or []:
                if isinstance(it, str) and it.strip():
                    raw.append(it.strip())
        if not raw and res.text:      # 兜底：模型没走工具而是回了 "SKILLS: a, b"
            flat = re.sub(r"\s+", " ", res.text.replace("`", ""))
            hit = re.search(r"skill[s]?\s*[:：]\s*(.+)", flat, re.I)
            body = hit.group(1) if hit else ""
            raw = [t.strip(" .。*\"'") for t in re.split(r"[,，、;；/]", body) if t.strip(" .。*\"'")]
    names, unknown = skills_mod.load_skill(skills, raw, loader="llm")
    trace.write(tool="load_skill", loader="llm", rc=0 if res is not None else 1,
                skills=names, unknown=unknown or None,
                elapsed_s=round(time.monotonic() - started, 1),
                excerpt=("模型加载 %d 条：%s" % (len(names), ", ".join(names)))
                        if names else "模型没有加载任何技能")
    return names


def _spec_stage(llm, trace: Trace, budget: Budget, prompt: str, system: str,
                messages: list, ports) -> tuple[dict, list[str]]:
    """spec：最多生成两次状态表。

    第 1 次不合格（含"回复里没有可解析的 json"）时，把**检查报告 + 上一次的原始回复**送回去要求
    改表；第 2 次仍不合格就把当前的表与报告一起交给生成阶段（模型据此写实现）。

    返回 `(table, issues)`：issues 为空表示表通过校验。
    """
    if budget.left() < 120:
        trace.write(tool="spec", rc=1, event="skip", attempt=1,
                    excerpt="预算不足 %0.fs，未生成状态表" % budget.left())
        return {}, ["预算不足，未生成状态表"]
    user = messages[1]["content"] + KIT.SPEC_TABLE_ONLY
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]

    table: dict = {}
    issues: list[str] = []
    last_text = ""
    for attempt in (1, 2):
        if attempt > 1:
            if budget.left() < 60:
                trace.write(tool="spec", rc=1, event="skip", attempt=attempt,
                            excerpt="预算剩余 %.0fs，跳过第二次改表" % budget.left())
                break
            prev = (json.dumps(table, ensure_ascii=False, indent=1)
                    if table else (last_text or "（上一版没有输出可解析的 json 块）")[:1500])
            msgs.append({"role": "user", "content": KIT.SPEC_TABLE_FIX % (
                "\n".join("- " + i for i in issues[:6]), prev)})
        text = _chat(llm, trace, budget, "spec", msgs, DUT_TIMEOUT, temperature=TEMP_FIRST)
        if text is None:
            trace.write(tool="spec", rc=1, event="table_check", attempt=attempt, states=0,
                        ok=False, excerpt="没有取到状态表（超时或服务失败）")
            return table, (issues or ["没有取到状态表（超时或服务失败）"])
        last_text = text
        msgs.append({"role": "assistant", "content": text})
        table = KIT.parse_spec(text) or {}
        renamed: dict = {}
        if table:
            table, renamed = KIT.align_spec(table, ports)
            if renamed:
                trace.write(tool="spec", event="align", attempt=attempt, renames=renamed,
                            excerpt="名字对齐 %d 处：%s" % (
                                len(renamed),
                                ", ".join("%s→%s" % (k, v) for k, v in list(renamed.items())[:4])))
        issues = KIT.validate_spec(table, ports, prompt) if table else [
            "回复里没有可解析的状态表 json（需要 kind/ states/ transitions）"]
        trace.write(tool="spec", rc=0 if not issues else 1, event="table_check", attempt=attempt,
                    states=len(table.get("states") or []), renamed=len(renamed) or None,
                    ok=not issues, excerpt=("；".join(issues) or "状态表通过")[:300])
        if not issues:
            return table, []
    return table, issues


def _spec_mismatch(code: str, table: dict) -> list[str]:
    """代码是否按状态表实现：表里**有条件**的转移，代码里不能写成无条件的。

    只查这一个方向（表有条件、代码无条件）：它正好覆盖"发布态忘了按输入分支"这类丢样本的错，
    而反向（表无条件、代码有条件）可能是模型把两行合并，不拦。
    """
    trans = table.get("transitions") or []
    if not trans:
        return []
    arms = tools.case_arms(code)
    if not arms:
        return []
    by_state: dict[str, list[dict]] = {}
    for t in trans:
        if isinstance(t, dict):
            by_state.setdefault(str(t.get("from") or ""), []).append(t)
    issues = []
    # 输出译码：表里 moore/out 给的是"状态 → 输出值"，代码必须是组合译码，
    # 不能把输出端口放进时钟块用 `<=` 赋值（那会晚一拍）。
    moore_ports = {k for v in (table.get("moore") or {}).values()
                   if isinstance(v, dict) for k in v}
    moore_ports |= {k for t in trans for k in (t.get("out") or {}) if isinstance(t.get("out"), dict)}
    clocked = " ".join(re.findall(r"always\s*@\s*\(\s*posedge.*?end", code or "", re.S))
    for port in sorted(moore_ports):
        if re.search(r"\b%s\s*<=" % re.escape(port), clocked):
            issues.append("output %s is a decode of the state per the table, but the code assigns it "
                          "with `<=` inside a clocked block (one cycle late); use "
                          "`assign %s = ...` or assign it combinationally" % (port, port))
    for st, rows in by_state.items():
        if not any((r.get("cond") or {}) for r in rows):
            continue                      # 表里该状态本来就是无条件的，跳过
        body = arms.get(st)
        if body is None:
            continue                      # 代码没用同名标签（可能 one-hot 或换个编码），跳
        if not any(re.search(r"\b%s\b" % re.escape(str(k)), body)
                   for r in rows for k in (r.get("cond") or {})):
            issues.append("state %s must branch on %s per the table, but the code leaves it "
                          "unconditionally" % (st, "/".join(sorted(
                              {str(k) for r in rows for k in (r.get("cond") or {})}))))
    return issues


def _first_version(text: str) -> str:
    """首版生成：从回复里取出整份模块（这是唯一允许产生新代码块的地方）。"""
    if tools.has_diffpatch(text or ""):
        # 首版还没有可打补丁的底稿；模型若误给补丁块，只能按其中 replace 的内容取整份模块。
        ok, patched, _note = tools.diffpatch_apply("", text)
        if ok and patched.strip():
            return patched
    return extract_code(text)

def _interface_guard(trace: Trace, source: str, prompt: str, interface: str,
                     want, attempt: int) -> tuple[str, int, str, str]:
    """接口守卫的统一入口：端口表不可信时整步跳过（只留一条 trace）。

    返回 `(源码, rc, 检查说明, 修复说明)`，与 `tools.interface_guard` 同形。
    """
    if not tools.ports_usable(want[0] if want else None,
                              want[1] if want else None, prompt):
        if not getattr(trace, "guard_skipped", False):   # 整题只留一条，避免刷屏
            trace.guard_skipped = True
            trace.write(tool="interface_guard", event="skip", attempt=attempt,
                        excerpt="端口表解析失败，跳过接口核对（结论不可信）")
        return source, 0, "", ""
    # "题面端口清单不符"这类软问题只在**本题第一次**出现时拦截一次：让模型按题面核对一遍，
    # 之后放行（题面措辞常不准，反复拦只会耗尽尝试次数）。位宽不符仍每次都拦（见 _check_interface）。
    strict = not getattr(trace, "guard_blocked_once", False)
    fixed, rc, msg, note = tools.interface_guard(source, prompt, interface, want,
                                                 strict_advisory=strict)
    if rc != 0 and tools.FIRST_GUARD_MARK in (msg or ""):
        trace.guard_blocked_once = True
        msg = msg.replace(tools.FIRST_GUARD_MARK, "")
    return fixed, rc, msg, note


def _criteria(trace: Trace, budget: Budget, prompt: str, ports, parsed: list,
              want, box: dict) -> None:
    """验证侧线程：只生成 judge 判据（题面解析数据机械生成，判据侧不调模型）。"""
    try:
        box["benches"] = _judge_benches(trace, budget, prompt, ports, dict(parsed), want)
    except Exception as exc:
        trace.write(tool="judge", rc=1, event="construct", result="fail",
                    excerpt="%s: %s" % (type(exc).__name__, exc))


def _probes(aux: dict) -> int:
    """统计周期中复位探针的条数（同步/异步复位只在两个时钟沿之间可见）。"""
    return sum(1 for w in (aux.get("mid.hex") or "").splitlines() if w.strip() and int(w, 16))


def _judge_benches(trace, budget: Budget, prompt: str, ports, data: dict, want) -> list[Bench]:
    """把 judge 计划变成可回放测试台，并先用全零桩验证测试台本身能跑。"""
    benches = []
    for kind, ticks, expected, skip, notes in judge.build(data, ports):
        tb, aux = replay_tb.build_tb(ports, ticks, expected, source="judge:" + kind,
                                     skip=skip)
        if not tb:
            trace.write(tool="judge", rc=1, event="construct", result="fail",
                        samples=len(expected), reset_probes=_probes(aux),
                        excerpt="%s 判据的测试台生成失败" % kind)
            continue
        trace.write(tool="judge", rc=0, event="construct", result="pass",
                    samples=len(expected), reset_probes=_probes(aux),
                    excerpt="%s 判据：%d 拍" % (kind, len(expected)))
        started = time.monotonic()
        status, note, stub = tools.validate_testbench(
            tb, prompt, ports.name, timeout_s=min(120.0, max(25.0, budget.left() - 120)),
            aux=aux, want=want)
        trace.write(tool="simulate", rc=0 if status == "ok" else 1,
                    result="pass" if status == "ok" else "error",
                    attempt=trace.round,
                    samples=(stub.samples if stub else None),
                    mismatches=(stub.mismatches if stub else None),
                    elapsed_s=round(time.monotonic() - started, 1),
                    excerpt=(stub.log if stub else "测试台未运行"))
        trace.write(tool="judge", rc=0 if status == "ok" else 1, event="validate",
                    result="pass" if status == "ok" else "fail",
                    samples=len(expected), reset_probes=_probes(aux),
                    excerpt=note[:200])
        if status == "ok":
            benches.append(Bench(kind, tb, ticks, aux, notes))
    return benches


# ----------------------------------------------------------------- simulate

def _verify(code: str, benches: list[Bench], budget: Budget, trace: Trace):
    """跑一遍 judge 判据：全部通过才算通过，任何一条失配即失败。

    判据跑不起来（环境/测试台/超时）就地丢弃并继续；一条都没跑成时返回 nobench，
    调用方据此按"无判据"降级，而不是记成通过。
    """
    if not benches:
        return False, None, SimVerdict("nobench", note="没有可用判据")
    for bench in list(benches):
        if budget.left() < 40:
            return False, None, SimVerdict("env", note="budget")
        started = time.monotonic()
        verdict = tools.RtlToolchain().simulate(
            code, bench.tb, timeout_s=min(SIM_TIMEOUT, max(40.0, budget.left() - 40)),
            aux=bench.aux)
        result = {"pass": "pass", "fail": "fail", "dut_error": "fail",
                  "timeout": "timeout"}.get(verdict.kind, "error")
        trace.write(tool="simulate", rc=0 if result == "pass" else 1,
                    result=result, attempt=trace.round,
                    samples=verdict.samples, mismatches=verdict.mismatches,
                    elapsed_s=round(time.monotonic() - started, 1),
                    excerpt=verdict.log)
        trace.write(tool="judge", rc=0 if result == "pass" else 1, event="verify",
                    result="pass" if result == "pass" else "fail",
                    samples=verdict.samples, reset_probes=_probes(bench.aux),
                    excerpt="%s 判据：%s 个失配" % (bench.kind, verdict.mismatches))
        if verdict.kind == "pass":
            continue
        if verdict.kind in ("env", "tb_error", "timeout"):
            benches.remove(bench)
            continue
        return False, bench, verdict
    if not benches:
        return False, None, SimVerdict("nobench", note="判据全部失效")
    return True, None, SimVerdict("pass")


def _evidence(bench: Bench, verdict: SimVerdict, ports) -> str:
    """把失配整理成 拍号/输入/期望/实际 的表格，作为修复的输入证据。"""
    rows = replay_tb.parse_mismatches(verdict.log or "")
    if rows and bench.ticks:
        return replay_tb.summarise(rows, bench.ticks, ports,
                                   notes=getattr(bench, "notes", None))
    keep = [ln for ln in (verdict.log or "").splitlines()
            if any(k in ln for k in ("MISMATCH", "Mismatches:", "ERROR:"))]
    return ("## 仿真失配（%s）\n\n```\n%s\n```"
            % (bench.kind, "\n".join(keep[:40]) or (verdict.log or "")[:2000]))


# ------------------------------------------------------------------- repair

def _repair(llm, trace: Trace, budget: Budget, prompt: str, interface: str, top: str,
            skills: list, names: list, code: str, evidence: str, summary: str,
            want, parsed_text: str = "") -> str:
    """修复一轮：给最小改动的提示词，补丁通过 diffpatch 工具下发（文本补丁兜底）。"""
    view = budget.sub(300.0, reserve=60.0)
    if view is None:
        return ""
    user = ("## 题目\n\n" + (prompt or "")
            + (parsed_text or "")
            + ("\n\n## 模块接口\n\n```verilog\n%s\n```" % interface if interface else "")
            + "\n\n## 当前实现\n\n```verilog\n%s\n```" % code
            + "\n\n" + evidence + "\n\n汇总：" + summary)
    messages = [{"role": "system", "content": _system(
        "system_repair.md", skills_mod.context(skills, names, lazy=SKILL_REFS_LAZY))},
        {"role": "user", "content": user}]
    res = _chat(llm, trace, budget, "repair", messages, 300.0, view=view,
                tools_=tools.schemas("diffpatch"), full=True)
    if res is None:
        return ""
    for call in res.tool_calls or []:
        fn = call.get("function") or {}
        if fn.get("name") != "diffpatch":
            continue
        try:
            args = json.loads(fn.get("arguments") or "{}")
        except ValueError:
            args = {}
        ok, patched, note = tools.diffpatch_tool(args if isinstance(args, dict) else {}, code)
        trace.write(tool="diffpatch", rc=0 if ok else 1,
                    edits=len((args or {}).get("edits") or []),
                    excerpt="%d -> %d 字符（%s）" % (len(code), len(patched or code), note[:60]))
        if ok:
            return patched
    text = res.text or ""
    if not text:
        return ""
    if tools.has_diffpatch(text):          # 兜底：模型仍按文本补丁块回答时也能用（仍是补丁，不是重写）
        applied, patched, note = tools.diffpatch_apply(code, text)
        trace.write(tool="diffpatch", rc=0 if applied else 1,
                    edits=tools.count_diffpatch_blocks(text),
                    excerpt="%d -> %d 字符（%s）" % (len(code), len(patched or code), note[:60]))
        if applied:
            return patched
    # 不允许整份重写：正文里出现完整代码块也不采纳，本次尝试按无效处理。
    if extract_code(text):
        trace.write(tool="diffpatch", rc=1, event="reject_rewrite",
                    excerpt="正文给了整份代码块但没有可用补丁，按无效尝试处理（只允许补丁）")
    return ""


# ------------------------------------------------------------------- helpers

def _chat(llm, trace: Trace, budget: Budget, role: str, messages: list,
          cap: float, view: Budget | None = None,
          temperature: float | None = None, tools_: list | None = None,
          full: bool = False):
    """一次 LLM 请求。

    `full=False` 返回文本（失败返回 None）；`full=True` 返回完整 LLMResult，
    调用方需要读 `tool_calls` 时用它。`tools_` 是要暴露给模型的 tool schema 列表。
    """
    active = view or budget
    timeout = active.call_timeout(cap)
    started = time.monotonic()
    try:
        res = llm.chat(messages, timeout_s=timeout, deadline=time.monotonic() + timeout,
                       max_tokens=min(llm.max_tokens, int(timeout * 30)), role=role,
                       temperature=temperature, tools=tools_)
    except Exception as exc:
        trace.write(tool="llm", rc=1, role=role, event="error",
                    elapsed_s=round(time.monotonic() - started, 1),
                    excerpt="%s: %s" % (type(exc).__name__, exc))
        return None
    calls = [((c.get("function") or {}).get("name") or "") for c in (res.tool_calls or [])]
    trace.write(tool="llm", rc=0, role=role,
                tokens_in=res.tokens_in, tokens_out=res.tokens_out,
                elapsed_s=round(time.monotonic() - started, 1),
                tool_call=",".join(n for n in calls if n) or None,
                excerpt="empty" if not res.text else "%d 字符" % len(res.text))
    return res if full else (res.text or "")


def _system(name: str, skills_text: str = "") -> str:
    """读系统提示词，并把本阶段选中的技能正文挂到 {{SKILLS}} 位置。"""
    with open(os.path.join(PROMPT_DIR, name), encoding="utf-8") as fh:
        text = fh.read().strip()
    if "{{SKILLS}}" in text:
        return text.replace("{{SKILLS}}", skills_text or "（本阶段没有额外技能）")
    # 模板里没有插槽时也要挂上：否则"修复阶段没有技能"会静默发生，事后极难发现。
    return text + ("\n\n## 本阶段挂载的技能\n\n" + skills_text if skills_text else "")


def _task_block(prompt: str, interface: str, top: str) -> str:
    """把题面与模块接口拼成提示词里固定的题目块。"""
    return ("## 题目\n\n" + (prompt or "(empty)")
            + "\n\n## 模块接口\n\n"
            + ("```verilog\n%s\n```" % interface if interface
               else "（题面里没有单独的接口文件；模块名 `%s`，端口按题面端口清单）" % top))


def _read_task(input_dir: str) -> tuple[str, str]:
    """读题目录下的 prompt.txt 与可选的 interface.txt。"""
    out = []
    for name in ("prompt.txt", "interface.txt"):
        try:
            with open(os.path.join(input_dir, name), encoding="utf-8") as fh:
                out.append(fh.read().strip())
        except OSError:
            out.append("")
    return out[0], out[1]


def _top(interface: str, prompt: str, want: tuple) -> str:
    """决定顶层模块名：命令行 > interface 里的 module 头（RTL赛道这个没用） > 端口表里的模块名。"""
    m = re.search(r"\bmodule\s+(\w+)", interface or "")
    return m.group(1) if m else (want[0] or "TopModule")


def _lint_timeout(budget: Budget) -> float:
    """根据剩余预算给 lint 一个合理的超时（20~120 秒）。"""
    return min(120.0, max(20.0, budget.left() - 60))


def _deliver(best: Best, trace: Trace, solution: str, started: float,
             note: str) -> None:
    """唯一的交付出口：把当前最好的代码落盘、写 done、关日志。

    幂等且线程安全：异常路径、守护线程、正常结束都会调用它，先到先得。
    """
    if _DELIVERED.is_set():
        return
    _DELIVERED.set()
    trace.round = 0        # 交付属于循环之外：done / stop 不带 round
    try:
        if best.code:
            best.flush()
        if not os.path.exists(solution):
            with open(solution, "w", encoding="utf-8") as fh:
                fh.write("")
        trace.write(tool="agent", event="done", level=LEVELS[best.level],
                    elapsed_s=round(time.monotonic() - started, 1),
                    excerpt="%s %d bytes (%s)" % (LEVELS[best.level], len(best.code), note))
    finally:
        trace.close()


def _guard(budget: Budget, best: Best, trace: Trace, solution: str,
           started: float) -> None:
    """守护线程：时间到点就终止一切并交付 best。

    - 剩余不足 ``GUARD_HARD_STOP``（含 ``AGENT_RESERVE_S`` 的预留）时，直接把 best
      写盘并 ``os._exit``：此时主线很可能正卡在一次 LLM 调用里，等不到它自己收尾。
    - 提前 ``GUARD_SOFT_STOP`` 秒置 ``budget.stop``，让还活着的阶段尽快收尾。
    """
    def run() -> None:
        while True:
            left = budget.left()
            if left <= GUARD_HARD_STOP:
                trace.write(tool="agent", event="stop",
                            excerpt="剩余 %.1fs，进入预留时间，强制交付当前 best" % left)
                _deliver(best, trace, solution, started, note="reserve")
                os._exit(0)
            if left <= GUARD_SOFT_STOP and not budget.stop.is_set():
                budget.stop.set()
                trace.write(tool="agent", event="stop",
                            excerpt="剩余 %.1fs，通知各阶段收尾" % left)
            time.sleep(0.5)

    threading.Thread(target=run, daemon=True, name="guard").start()


def _install_signals(best: Best, trace: Trace, solution: str, started: float) -> None:
    """被 SIGTERM/SIGINT 打断时也把 best 交出去（SIGKILL 无法拦截）。"""
    def handler(signum, _frame):
        trace.write(tool="agent", rc=1, event="stop",
                    excerpt="收到信号 %d，交付当前 best" % signum)
        _deliver(best, trace, solution, started, note="signal")
        os._exit(0)

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, handler)
        except (ValueError, OSError):
            pass


if __name__ == "__main__":
    raise SystemExit(main())
