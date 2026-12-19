"""题面结构化数据解析器

    * `parse(prompt, ports)`   —— 从题面机械解析出 kmap / table / waveform / fsm 四类结构；
    * `render(parsed)`         —— 把解析结果渲染成 DUT 提示词里的 JSON + 逐行转写；
    * `parse_spec/normalize_spec/align_spec/validate_spec` —— spec 用的状态表（由 LLM 产出，
      结构与本解析器给出的 fsm 完全一致；对齐与校验完全机械，表只进 DUT 提示词、不进判据）。

解析器只认"题面里出现的确定性结构"，不猜语义。
"""

from __future__ import annotations

import json
import re

from .tools import CLOCK_RE, RESET_RE, ports_from_prompt


_WAIT_KEYS = ("count", "counts", "cycles", "cycle", "ticks", "tick", "delay", "wait",
             "length", "len", "limit", "n", "hits", "repeat")
_COUNTER_NAME = re.compile(
    r"^(?:(?:cnt|count|counter|idx|index|cyc|cycle|cycles|tick|ticks|delay|wait|n)(?:_|$)"
    r"|[ijknt](?:_|$))", re.I)


#: 题面明确给出"固定时长/间隔/保持"的措辞：这时"只有无条件边"的状态是要求的形状。
_DURATION_RE = re.compile(
    # "for one clock cycle" / "for two cycles" / "for exactly three clock cycles"
    r"for\s+(?:exactly\s+)?(?:one|two|three|four|\d+)\s+(?:clock\s+)?cycles?"
    # "one clock cycle" / "for one cycle"
    r"|for\s+one\s+cycle|one\s+clock\s+cycle"
    # "permanently (until reset)"：保持到复位
    r"|permanently"
    # "within at most two clock cycles"
    r"|within\s+(?:at\s+most\s+)?(?:one|two|three|\d+)\s+(?:clock\s+)?cycles?"
    # 明确的间隔/等待措辞
    r"|wait\s+(?:for\s+)?(?:one|two|three|\d+)?\s*(?:clock\s+)?cycles?"
    r"|(?:a|one)\s+cycle\s+gap|idle\s+cycle", re.I)


def _prompt_fixes_duration(prompt: str) -> bool:
    """题面是否规定了固定时长/间隔/保持段（决定"无条件边"是否合法）。"""
    return bool(_DURATION_RE.search(prompt or ""))


def _is_wait_state(rows: list, state: str, by: dict) -> bool:
    """这个"只有无条件边"的状态是否其实是等待/计数状态。

    三种合法形态（都不算缺陷）：
      1. 自环：`from == to`，表示原地等待（等事件、等拍数）；
      2. 行上带计数字段：`count/cycles/ticks/delay/...`，表示"等够 N 拍再走"；
      3. 条件是本地计数器而不是端口：`cond` 的键名像 `cnt`/`i`/`cycles`。
    """
    for r in rows:
        if r.get("from") == r.get("to"):
            return True
        if any(k in r for k in _WAIT_KEYS) and r.get("from") == state:
            if any(isinstance(r.get(k), (int, float)) or isinstance(r.get(k), str)
                   for k in _WAIT_KEYS if k in r):
                return True
        cond = r.get("cond")
        if isinstance(cond, dict) and cond and any(_COUNTER_NAME.match(str(k)) for k in cond):
            return True
    return False


class PromptKit:
    """题面结构化数据的唯一入口：解析器、渲染、spec 表的生成与校验。"""

    #: 支持的结构类型（顺序即解析顺序）
    KINDS = ("kmap", "table", "waveform", "fsm")

    #: spec 第一段的指令：只要状态表
    SPEC_TABLE_ONLY = """
## Before the code: write the state table

First output one ```json block describing the machine. Use **exactly this schema** - the same one the
prompt parser emits for a state machine (`kind: "fsm"`), so the table can be read back mechanically:

```json
{"kind": "fsm",
 "states": ["A", "B"],
 "inputs": ["s"],
 "outputs": ["z"],
 "reset_state": "A",
 "encoding": {"A": 0, "B": 1},
 "transitions": [{"from": "A", "cond": {"s": 1}, "to": "B", "out": {}},
                 {"from": "A", "cond": {"s": 0}, "to": "A", "out": {}},
                 {"from": "B", "cond": {"s": 1}, "to": "B", "out": {"z": 1}},
                 {"from": "B", "cond": {"s": 0}, "to": "A", "out": {"z": 0}}],
 "moore": {"A": {"z": 0}, "B": {"z": 1}}}
```

Rules for the table (it is checked mechanically before your code is accepted):

- `kind` must be `"fsm"`; `states` lists every state; `encoding` gives each state an integer.
- `transitions`: one entry per outgoing edge, with `from`, `cond`, `to`, `out`.
  `cond` maps **input port names** to `0`/`1` and only lists the inputs that edge constrains (`{}` means
  unconditional). `out` holds Mealy outputs (usually `{}` when the machine is Moore).
- `moore` maps a state to the output values it asserts in that state (`{"state": {"port": value}}`);
  use `{}` for states that assert nothing extra.
- `outputs` is the list of output port names that `moore`/`out` may reference; `inputs` is the list of
  input port names that `cond` may reference.
- every state except the reset state must have **at least one transition that reads an input**, unless it
  is a wait/count state (a self-loop, a `count`/`cycles` field, or a condition on a local counter);
- a state that asserts an output must also have an input-dependent transition (the cycle that shows the
  result is also the first sample of the next window).

Output ONLY the json block - no Verilog yet.
"""

    #: spec 第二段的指令模板：表已确认，作为契约
    WITH_TABLE = """
## This state table is already checked and is the contract

Implement exactly this table. Do not add or remove states or transitions, and do not change a transition's target. Decode the outputs from the states as the table says.

```json
%s
```

Then output the complete Verilog module in one ```verilog block. Nothing else.
"""

    SPEC_TABLE_FIX = """
## The table you wrote failed the mechanical check

Issues found:

```
%s
```

Your table:

```json
%s
```

Fix **the table** and output the corrected json block only (same schema, `kind: "fsm"`). Do not write Verilog.
The usual causes are: a state whose only outgoing transition is unconditional (it swallows one sample per
window), a transition that targets the wrong state for that input, an output decoded on the state that shows
the result instead of the state that decides it, or a state that can never be reached.
"""

    WITH_TABLE_ISSUES = """
## This state table is your own draft, and the mechanical check rejected it

Do **not** rewrite the table - it is not the deliverable. Read it together with the check report, decide which
rows are wrong, and write the implementation from the prompt: where the report complains, trust the prompt's
wording rather than the table.

```json
%s
```

Check report:

```
%s
```

Known failure modes behind those messages: a state that only ever moves unconditionally swallows one sample per
window; a transition that targets a state for the wrong input; an output decode attached to the state that shows
the result rather than the state that decides it. Fix the structure in the code, not in the table.

Then output the complete Verilog module in one ```verilog block. Nothing else.
"""

    # ---------------------------------------------------------------- 解析

    def parse(self, prompt: str, ports) -> list[tuple[str, dict]]:
        """按 KINDS 顺序解析题面，丢掉"名字对不上端口表"的结果。"""
        out: list[tuple[str, dict]] = []
        for kind in self.KINDS:
            try:
                data = _PARSERS[kind](prompt or "")
            except Exception:
                data = None
            if data and self.plausible(data, ports):
                out.append((data["kind"], data))
        return out

    def plausible(self, data: dict, ports) -> bool:
        """解析结果里出现的信号名必须能在端口表里找到（大小写不敏感）。

        对不上的解析结果是"读错了表"而不是"表有错"，宁可丢掉也不能拿它当判据。
        """
        names = {n for n, _w in ports.inputs} | {n for n, _w in ports.outputs}
        names |= {ports.clock, ports.reset} - {None}
        low = {n.lower() for n in names}

        def named(c: str) -> bool:
            return c in names or c.lower() in low   # 表里可能印 `J` 而端口是 `j`

        kind = data["kind"]
        if kind == "kmap":
            return all(named(v) or named(v.split("[")[0])
                       for v in data["col_vars"] + data["row_vars"])
        if kind == "table":
            cols = (data.get("inputs") or []) + (data.get("outputs") or [])
            return all(named(c) for c in cols)
        if kind == "waveform":
            return all(named(x) for x in data["signals"])
        if kind == "fsm":
            return all(named(x) for x in data["inputs"] + data["outputs"] if x != "*")
        return True

    # ---------------------------------------------------------------- 渲染

    def render(self, parsed: list[tuple[str, dict]]) -> str:
        """把解析结果渲染成提示词里的块：JSON 原文 + 逐行/逐格转写。"""
        if not parsed:
            return ""
        parts = ["## 题面结构化解析（机械解析结果，字段含义见对应技能的 reference）"]
        for kind, data in parsed:
            parts.append("### %s\n\n```json\n%s\n```"
                         % (kind, json.dumps(data, ensure_ascii=False)))
            flat = _flat_table(kind, data)
            if flat:
                parts.append(flat)
        return "\n\n".join(parts)

    # ------------------------------------------------------------ spec 表

    def parse_spec(self, text: str) -> dict | None:
        """从模型回复里取出状态表 json，并归一化成与 parse 的 fsm 完全相同的结构。

        认 `kind="fsm"` 的新格式；也容忍模型按老格式写成 `outputs: {state: {port: v}}`，这里统一
        折成 `outputs`（端口名列表）+ `moore`（状态→输出值），与 `_fsm_assemble` 的输出同形。
        """
        for block in re.findall(r"```(?:json)?\s*\n(.*?)```", text or "", re.S):
            try:
                obj = json.loads(block)
            except ValueError:
                continue
            if isinstance(obj, dict) and "states" in obj and "transitions" in obj:
                return self.normalize_spec(obj)
        return None

    def normalize_spec(self, table: dict) -> dict:
        """把状态表补全成 parse 侧 fsm 的字段集合（kind/inputs/outputs/encoding/moore/...）。"""
        import difflib

        out = dict(table)
        out["kind"] = "fsm"
        states = [x for x in (out.get("states") or []) if isinstance(x, str)]
        trans = [t for t in (out.get("transitions") or []) if isinstance(t, dict)]
        moore = out.get("moore") if isinstance(out.get("moore"), dict) else {}
        dec = out.get("outputs")
        if isinstance(dec, dict):                 # 老格式：outputs 是 state -> {port: value}
            for st, values in dec.items():
                if isinstance(values, dict) and values:
                    moore.setdefault(st, dict(values))
            out.pop("outputs", None)
            dec = None
        outs = dec if isinstance(dec, list) else sorted(
            {k for v in moore.values() if isinstance(v, dict) for k in v})
        ins = out.get("inputs")
        if not isinstance(ins, list):
            ins = sorted({k for t in trans for k in (t.get("cond") or {})})
        out["states"], out["transitions"], out["moore"] = states, trans, moore
        out["inputs"], out["outputs"] = [str(x) for x in ins], [str(x) for x in outs] or ["*"]
        enc = out.get("encoding")
        if not isinstance(enc, dict) or set(enc) != set(states):
            enc = {st: i for i, st in enumerate(states)}
        out["encoding"] = {st: enc.get(st, i) for i, st in enumerate(states)}
        out["reset_state"] = out.get("reset_state") or (states[0] if states else "")
        return out

    def align_spec(self, table: dict, ports) -> tuple[dict, dict]:
        """把状态表里引用的信号名对齐到真实端口名，返回 (对齐后的表, 重命名映射)。

        模型常用题面里的叫法（`in_byte` / `byte_i` / `din`）而不是端口表里的名字，
        直接校验会整表打回，而它其实只差一个名字。这里做一次确定性的名字归一：
        精确命中 → 常见前后缀（in_/i_/din_/_in/_i/_din ...）→ 去掉下划线 → 近似匹配。
        """
        if not isinstance(table, dict):
            return table, {}

        import difflib

        ins = [n for n, _w in ports.inputs]
        outs = [n for n, _w in ports.outputs]
        cands = ins + outs
        low = {c.lower(): c for c in cands}
        flat = {c.lower().replace("_", ""): c for c in cands}
        prefixes = ("in_", "i_", "din_", "d_", "input_")
        suffixes = ("_in", "_i", "_din", "_d", "_input", "_out", "_o", "_dout", "_output")

        def resolve(name):
            if not isinstance(name, str) or not name.strip():
                return None
            k = name.strip().lower()
            if k in low:
                return low[k]
            for pre in prefixes:
                if k.startswith(pre) and k[len(pre):] in low:
                    return low[k[len(pre):]]
            for suf in suffixes:
                if k.endswith(suf) and k[:-len(suf)] in low:
                    return low[k[:-len(suf)]]
            if k.replace("_", "") in flat:
                return flat[k.replace("_", "")]
            # 反向前后缀：模型写 `byte`，端口叫 `in_byte` / `byte_in`
            for pre in prefixes:
                if (pre + k) in low:
                    return low[pre + k]
            for suf in suffixes:
                if (k + suf) in low:
                    return low[k + suf]
            # 子串包含：端口名包含该词且唯一（`valid` ⊂ `valid_in`）
            sub = [c for c in cands if k and k in c.lower()]
            if len(sub) == 1:
                return sub[0]
            m = difflib.get_close_matches(k, list(low), n=1, cutoff=0.85)
            return low[m[0]] if m else None

        renamed: dict[str, str] = {}
        out = dict(table)
        for key in ("transitions", "outputs", "moore"):
            pass

        trans = table.get("transitions")
        if isinstance(trans, list):
            fixed = []
            for t in trans:
                if not isinstance(t, dict):
                    fixed.append(t)
                    continue
                t2 = dict(t)
                for key in ("cond", "out"):        # cond：读输入；out：Mealy 写输出
                    vals = t.get(key)
                    if isinstance(vals, dict):
                        alias = {}
                        for k, v in vals.items():
                            real = resolve(k) if k not in low else k
                            if real and real != k:
                                renamed[k] = real
                            if real:
                                alias[real] = v
                            elif key == "out":
                                renamed[k] = ""      # 输出名解析不了：只是注释，去掉
                            else:
                                alias[k] = v         # 输入名解析不了：原样保留，让校验去报错
                        t2[key] = alias
                fixed.append(t2)
            out["transitions"] = fixed

        for key in ("inputs", "outputs"):
            names = table.get(key)
            if isinstance(names, list):
                kept = []
                for n in names:
                    real = resolve(n) if n not in low else n
                    if real and real != n:
                        renamed[n] = real
                    kept.append(real or n)
                out[key] = kept

        for key in ("outputs", "moore"):
            dec = table.get(key)
            if isinstance(dec, dict):
                fixed = {}
                for st, values in dec.items():
                    if isinstance(values, dict):
                        alias = {}
                        for k, v in values.items():
                            real = resolve(k) if k not in low else k
                            if real and real != k:
                                renamed[k] = real
                            if real:
                                alias[real] = v
                            else:
                                renamed[k] = ""     # 解析不了的输出名：从契约里去掉
                        fixed[st] = alias
                    else:
                        fixed[st] = values
                out[key] = fixed
        return out, renamed

    def validate_spec(self, table: dict, ports, prompt: str = "") -> list[str]:
        """机械校验状态表：结构合法 + 没有"只走无条件边"的空转状态。"""
        states = table.get("states") or []
        trans = table.get("transitions") or []
        if not isinstance(states, list):
            return ["states must be a list of names"]
        if not isinstance(trans, list):
            return ["transitions must be a list of objects"]
        states = [x for x in states if isinstance(x, str)]
        trans = [x for x in trans if isinstance(x, dict)]
        ins = {n for n, _w in ports.inputs}
        outs = {n for n, _w in ports.outputs}
        if not states:
            return ["table has no states"]
        if not trans:
            return ["table has no transitions"]
        issues = []
        if any(t.get("from") not in states or t.get("to") not in states for t in trans):
            issues.append("a transition references an unknown state")
        def _unknown_cond(t) -> set:
            """条件里引用的、既不是端口也不像本地计数器的名字。"""
            return {k for k in set(t.get("cond") or {}) - ins
                    if not _COUNTER_NAME.match(str(k))}

        bad = sorted({k for t in trans for k in _unknown_cond(t)})
        if bad:
            issues.append("a condition references an input that is not a port: %s" % ", ".join(bad[:4]))
        by = {}
        for t in trans:
            by.setdefault(t.get("from"), []).append(t)
        reset = table.get("reset_state") or table.get("start_state") or states[0]
        for s in states:
            rows = by.get(s) or []
            if not rows:
                issues.append("state %s has no outgoing transition" % s)
                continue
            if s == reset:
                continue
            if not any(r.get("cond") for r in rows) and not _is_wait_state(rows, s, by):
                # 题面自己规定了"固定时长/间隔"的段（"for one clock cycle"、"for two cycles"、
                # "permanently"、"stays"）时，无条件转移是**要求的形状**，不算缺陷。
                if _prompt_fixes_duration(prompt):
                    continue
                issues.append("state %s has only unconditional transitions: it never samples the input "
                              "(an idle/result state that drops one sample per window)" % s)
        # 输出：parse 侧 fsm 的形态是 moore = {state: {port: value}}，outputs 只是端口名列表。
        moore = table.get("moore")
        if moore is None:
            legacy = table.get("outputs") or {}
            moore = legacy if isinstance(legacy, dict) else {}
        if not isinstance(moore, dict):
            issues.append("moore must be an object mapping state -> {port: value}")
            moore = {}
        for st, values in moore.items():
            if not isinstance(values, dict):
                issues.append("moore[%s] must be an object" % st)
                continue
            if st not in states:
                issues.append("moore references an unknown state %s" % st)
            if not any(v for v in values.values()):
                continue
            rows = by.get(st) or []
            if rows and not any(r.get("cond") for r in rows) and not _is_wait_state(rows, st, by):
                # 同上：题面规定了固定时长/保持段时，这个"断言输出又不读输入"的状态是要求的
                # （例如"输出 f 保持一个时钟周期"的那一拍）。
                if not _prompt_fixes_duration(prompt):
                    issues.append("state %s asserts an output but its transitions never read the input"
                                  % st)
        names = {k for v in moore.values() if isinstance(v, dict) for k in v}
        names |= {k for t in trans for k in (t.get("out") or {}) if isinstance(t.get("out"), dict)}
        wrong = sorted(names - outs - {n for n in (table.get("outputs") or []) if isinstance(table.get("outputs"), list)})
        if wrong:
            issues.append("outputs reference a name that is not a port: %s" % ", ".join(wrong[:4]))
        return issues

    def looks_like_fsm(self, prompt: str) -> bool:
        """题面是否真的在描述状态机（决定是否让模型先出一份状态表）。"""
        return bool(_FSM.search(prompt or ""))


# ============================================================== K-map 解析

_KMAP_CELL = re.compile(r"^[01dxz?\-]$", re.I)
_KMAP_BITS = re.compile(r"^[01]+$")
_NAME = re.compile(r"^[A-Za-z_]\w*$")
_KMAP_AXIS = re.compile(r"^(?:[A-Za-z_]\w*\[\d+\])+$")
_KMAP_INDEXED = re.compile(r"^([A-Za-z_]\w*)\[(\d+)\]$")


def _kmap_axis(tok: str) -> bool:
    """一个轴标签是否像变量名（`ab`）或带下标的变量串（`x[2]x[3]`）。"""
    return bool(_NAME.fullmatch(tok) or _KMAP_AXIS.fullmatch(tok))


def _kmap_vars(tok: str) -> list[str]:
    """轴标签 → 变量列表：`ab` → [a, b]；`x[2]x[3]` → [x[2], x[3]]。"""
    return re.findall(r"[A-Za-z_]\w*\[\d+\]", tok) if _KMAP_AXIS.match(tok) else list(tok)


def _kmap_shift(names: list[str]) -> list[str]:
    """`x[1]..x[n]` 这种 1 起编的下标整体减一，其余原样返回。"""
    idx = [_KMAP_INDEXED.match(n) for n in names]
    if not names or not all(idx):
        return names
    nums = [int(m.group(2)) for m in idx]
    if min(nums) != 1 or max(nums) != len(names):
        return names
    return ["%s[%d]" % (m.group(1), n - 1) for m, n in zip(idx, nums)]


def _kmap_tokens(line: str) -> list[str]:
    """一行拆成单元格：有竖线按竖线拆，否则按空白拆。"""
    return [t.strip() for t in line.split("|") if t.strip()] if "|" in line else line.split()


def _kmap_row(line: str, ncols: int) -> tuple[str, list[str]] | None:
    """解析一行数据（行标签 + ncols 个格）；不合法返回 None。"""
    tok = _kmap_tokens(line)
    if len(tok) < 2 or not _KMAP_BITS.match(tok[0]):
        return None
    cells = tok[1:]
    if len(cells) == 1 and ncols > 1 and len(cells[0]) == ncols:
        cells = list(cells[0])
    if len(cells) != ncols or not all(_KMAP_CELL.match(c) for c in cells):
        return None
    return tok[0], ["d" if c.lower() in "xz?-" else c for c in cells]


def _parse_kmap(prompt: str) -> dict | None:
    """K-map：找到"列表头 + 若干行"的网格，连同轴变量一起返回。"""
    lines = (prompt or "").splitlines()
    for i, line in enumerate(lines):
        tok = _kmap_tokens(line)
        if len(tok) < 3 or not all(_KMAP_BITS.match(t) for t in tok[1:]):
            continue
        if not _KMAP_BITS.match(tok[0]) and not (_NAME.match(tok[0]) or _KMAP_AXIS.match(tok[0])):
            continue
        labels = tok[1:]
        if len({len(t) for t in labels}) != 1:
            continue
        rows, cells = [], []
        for follow in lines[i + 1:]:
            got = _kmap_row(follow, len(labels))
            if got is None:
                continue
            rows.append(got[0])
            cells.append(got[1])
        if len(rows) < 2 or len({len(r) for r in rows}) != 1:
            continue
        if len(set(rows)) != len(rows) or len(set(labels)) != len(labels):
            continue

        above = next((ln.strip() for ln in reversed(lines[:i]) if ln.strip()), "")
        col_vars = _kmap_vars(above) if len(above.split()) == 1 and _kmap_axis(above) else []
        row_vars = _kmap_vars(tok[0]) if _kmap_axis(tok[0]) else []

        # 轴变量没印：按端口声明顺序补齐剩下的输入
        widths = {"col": len(labels[0]), "row": len(rows[0])}
        ins = [n for d, _w, n in ports_from_prompt(prompt)[1] if d == "input"]
        if len(col_vars) != widths["col"]:
            col_vars = [n for n in ins if n not in row_vars][:widths["col"]]
        if len(row_vars) != widths["row"]:
            row_vars = [n for n in ins if n not in col_vars][:widths["row"]]
        if len(col_vars) != widths["col"] or len(row_vars) != widths["row"]:
            continue
        merged = _kmap_shift(col_vars + row_vars)
        col_vars, row_vars = merged[:len(col_vars)], merged[len(col_vars):]
        return {"kind": "kmap", "col_vars": col_vars, "row_vars": row_vars,
                "cols": labels, "rows": rows, "cells": cells}
    return None


# ============================================================== 真值表解析

_TABLE_BIT = re.compile(r"^[01xz\-]$", re.I)
_ONES = re.compile(r"logic-?1 when (.+?)(?:appears|on the inputs)", re.S | re.I)
_ZEROS = re.compile(r"logic-?0 when (.+?)(?:appears|on the inputs)", re.S | re.I)


def _table_cells(line: str) -> list[str] | None:
    """按竖线拆一行表格；不是表格行返回 None。"""
    if "|" not in line:
        return None
    cells = [c.strip() for c in line.split("|")]
    cells = [c for c in (cells[1:] if cells[0] == "" else cells)
             if c != "" or len(cells) > 2]
    return cells or None


def _parse_minterms(prompt: str) -> dict | None:
    """"logic-1 when 2, 7 appears" 这类叙述 → 全行真值表（未列的输入是 don't-care）。"""
    one, zero = _ONES.search(prompt), _ZEROS.search(prompt)
    if not (one and zero):
        return None
    ones = {int(x) for x in re.findall(r"\d+", one.group(1))}
    zeros = {int(x) for x in re.findall(r"\d+", zero.group(1))}
    if not ones or not zeros:
        return None
    n = max(ones | zeros).bit_length()
    if not 2 <= n <= 6:
        return None
    rows = []
    for v in range(1 << n):
        bits = [(v >> (n - 1 - k)) & 1 for k in range(n)]
        rows.append(bits + [1 if v in ones else 0 if v in zeros else None])
    return {"kind": "table", "inputs": None, "outputs": [], "rows": rows}


def _parse_table(prompt: str) -> dict | None:
    """ASCII 真值表：表头是列名，下面每行是 0/1（x/z/- 记作 None）。"""
    lines = prompt.splitlines()
    for i, line in enumerate(lines):
        head = _table_cells(line)
        if not head or len(head) < 3 or not all(_NAME.match(c) for c in head):
            continue
        rows = []
        for follow in lines[i + 1:]:
            cells = _table_cells(follow)
            if not cells or len(cells) != len(head) or not all(_TABLE_BIT.match(c) for c in cells):
                if rows:
                    break
                continue
            rows.append([None if c.lower() in "xz-" else int(c) for c in cells])
        if rows:
            return {"kind": "table", "inputs": head[:-1], "outputs": [head[-1]],
                    "rows": rows}
    return None


def _parse_truth(prompt: str) -> dict | None:
    """真值表入口：先试 minterm 叙述，再试 ASCII 表。"""
    return _parse_minterms(prompt or "") or _parse_table(prompt or "")


# =============================================================== 波形表解析

_WAVE_HDR = re.compile(r"^\s*time\b(.*)$", re.I)
_WAVE_ROW = re.compile(r"^\s*(\d+)\s*ns\b(.*)$", re.I)
_WAVE_CLK = re.compile(r"^(clk|clock|ck)(_\w+)?$", re.I)
_WAVE_OWNER = re.compile(r"\bmodule\s+[A-Z]\b|\bsubmodule\b|\binstantiat", re.I)


def _parse_waveform(prompt: str) -> dict | None:
    """波形表：`time …` 表头 + `N ns` 数据行；顺带认一下时钟列。

    "这块表属于别的模块"（题面里先提到 module/submodule）时放弃，
    避免把别人的波形当成 DUT 的。
    """
    lines = (prompt or "").splitlines()
    for i, line in enumerate(lines):
        head = _WAVE_HDR.match(line)
        if not head:
            continue
        signals = head.group(1).split()
        if len(signals) < 2:
            continue
        rows = []
        for follow in lines[i + 1:]:
            row = _WAVE_ROW.match(follow)
            if not row:
                if rows:
                    break
                continue
            vals = row.group(2).split()
            if len(vals) != len(signals):
                if rows:
                    break
                continue
            rows.append([int(row.group(1))] + vals)
        if len(rows) < 4:
            continue
        intro = " ".join(ln.strip() for ln in lines[max(0, i - 3):i] if ln.strip())
        if _WAVE_OWNER.search(intro):
            continue
        clocks = [s for s in signals if _WAVE_CLK.match(s)]
        return {"kind": "waveform", "signals": signals,
                "clock": clocks[0] if len(clocks) == 1 else None, "rows": rows}
    return None


# ================================================================= FSM 解析

_STATE = r"(?:[A-Za-z_]\w*|\d+'[bBoOdDhH][0-9a-fA-F_]+|[01]+)"
_ARROW = re.compile(rf"^\s*({_STATE})\s*(?:\(([^()]*)\))?\s*-{{2,}}\s*(.*?)\s*-{{2,}}>\s*({_STATE})\s*$")
_COND = re.compile(r"([A-Za-z_]\w*)\s*=\s*([01])")
_PAIR = re.compile(r"([A-Za-z_]\w*)\s*\[[^\]]*\]\s*=\s*([01])")
_PAREN = re.compile(r"\(([^()]*)\)")
_RESET = re.compile(
    r"reset\w*\s+(?:the\s+fsm\s+)?(?:in)?to\s+(?:state\s+)?([A-Za-z_]\w*)"
    r"|reset(?:\s+state)?\s+(?:is|=)\s+([A-Za-z_]\w*)", re.I)


def _fsm_values(text: str) -> dict:
    """箭头旁/状态后的输出写法 → 字典。

    `out=1` → {out: 1}；裸 `1` 或 `(0, 0)` → {'*': [1]} / {'*': [0, 0]}（按端口顺序填）。
    """
    text = (text or "").strip()
    pairs = _COND.findall(text)
    if pairs:
        return {k: int(v) for k, v in pairs}
    if re.fullmatch(r"[01](\s*,\s*[01])*", text):
        return {"*": [int(b) for b in re.findall(r"[01]", text)]}
    return {}


def _fsm_reset_state(prompt: str, states: list[str]) -> str | None:
    """题面里 "reset to state X" / "reset state is X" 的那个 X（必须是已知状态）。"""
    for m in _RESET.finditer(prompt or ""):
        name = m.group(1) or m.group(2)
        if name in states:
            return name
    return None


def _fsm_encoding(prompt: str, states: list[str]) -> dict[str, int]:
    """状态 → 位的映射（one-hot 的位号，或二进制编码的序号）。

    优先级：题面里有显式的 `A=4'b0001` 声明 → 用它；
    状态名自带序号（S0..S9）→ 按序号；
    否则按出现顺序编号。
    """
    found = {}
    for name, bits in re.findall(r"\b([A-Za-z_]\w*)\s*=\s*\d*'[bB]([01_]+)", prompt or ""):
        if name not in states:
            continue
        value = int(bits.replace("_", ""), 2)
        if value and value & (value - 1) == 0:
            found[name] = value.bit_length() - 1
    if len(found) == len(states) and sorted(found.values()) == list(range(len(states))):
        return found
    shapes = [re.fullmatch(r"[A-Za-z_]*?(\d+)", s) for s in states]
    numbers = [int(m.group(1)) for m in shapes if m]
    if len(numbers) == len(states) and sorted(numbers) == list(range(len(states))):
        return {s: n for s, n in zip(states, numbers)}
    return {s: i for i, s in enumerate(states)}


def _fsm_assemble(trans: list[dict], moore: dict, prompt: str) -> dict | None:
    """把转移表 + 输出表拼成 fsm 解析结果（状态从转移里边收集）。"""
    states: list[str] = []
    for t in trans:
        for s in (t["from"], t["to"]):
            if s not in states:
                states.append(s)
    if len(states) < 2:
        return None
    return {"kind": "fsm", "states": states,
            "inputs": sorted({k for t in trans for k in t["cond"]}),
            "outputs": sorted({k for m in moore.values() for k in m if k != "*"}) or ["*"],
            "reset_state": _fsm_reset_state(prompt, states) or states[0],
            "encoding": _fsm_encoding(prompt, states),
            "transitions": trans, "moore": moore}


def _fsm_single_input(prompt: str) -> str | None:
    """图里那个唯一的标量输入名——好让裸写的 `--0-->` 知道自己在判谁。"""
    names = [n for d, w, n in ports_from_prompt(prompt)[1]
             if d == "input" and w == 1 and not CLOCK_RE.match(n)
             and not RESET_RE.match(n)]
    return names[0] if len(names) == 1 else None


def _parse_arrows(prompt: str) -> dict | None:
    """箭头图：`A (0) --1--> B` 一行一条转移，括号里是 Moore 输出。"""
    single = _fsm_single_input(prompt)
    trans, moore = [], {}
    for line in prompt.splitlines():
        m = _ARROW.match(line)
        if not m:
            continue
        cond_text, out_text = m.group(3), ""
        inner = _PAREN.search(cond_text)
        if inner:
            out_text = inner.group(1)
            cond_text = cond_text[:inner.start()] + " " + cond_text[inner.end():]
        cond = {k: int(v) for k, v in _COND.findall(cond_text)}
        bare = re.fullmatch(r"[01]", cond_text.strip())
        if bare and single:
            cond = {single: int(bare.group(0))}
        trans.append({"from": m.group(1), "to": m.group(4),
                      "cond": cond, "out": _fsm_values(out_text)})
        state_out = _fsm_values(m.group(2) or "")
        if state_out:
            moore[m.group(1)] = state_out
    if len(trans) < 3:
        return None
    return _fsm_assemble(trans, moore, prompt)


def _parse_state_table(prompt: str) -> dict | None:
    """状态转移表：表头给出输入与"in=0/in=1"两组次态列，行首是当前状态。"""
    lines = prompt.splitlines()
    for i, line in enumerate(lines):
        low = line.lower()
        if "|" not in line or "state" not in low or "next" not in low:
            continue
        head = [c.strip() for c in line.split("|")]
        if len(head) < 3:
            continue
        pairs = _PAIR.findall(head[1]) or _COND.findall(head[1])
        if not pairs:
            continue
        name, vals = pairs[0][0], [int(v) for _n, v in pairs]
        out_name = None
        found = re.search(r"(?:output|out)\s+([A-Za-z_]\w*)?", head[2], re.I)
        if found:
            out_name = found.group(1)

        trans, moore = [], {}
        for follow in lines[i + 1:]:
            cells = [c.strip() for c in follow.split("|")]
            if len(cells) < 3 or not re.fullmatch(_STATE, cells[0]):
                continue
            nxt = [t.strip() for t in cells[1].split(",")]
            if len(nxt) != len(vals) or not all(re.fullmatch(_STATE, t) for t in nxt):
                continue
            for v, to in zip(vals, nxt):
                trans.append({"from": cells[0], "to": to, "cond": {name: v}, "out": {}})
            if re.fullmatch(r"[01]+", cells[2]):
                moore.setdefault(cells[0], {})[out_name or "*"] = int(cells[2], 2)
        if len(trans) < 3:
            continue
        return _fsm_assemble(trans, moore, prompt)
    return None


def _parse_fsm(prompt: str) -> dict | None:
    """状态机入口：先试箭头图，再试状态转移表。"""
    return _parse_arrows(prompt or "") or _parse_state_table(prompt or "")


#: 结构类型 → 解析函数
_PARSERS = {"kmap": _parse_kmap, "table": _parse_truth,
            "waveform": _parse_waveform, "fsm": _parse_fsm}


# ============================================================ 渲染用的转写

def _bit_of(var: str) -> int | None:
    """从 `x[3]` 或 `x3` 里取出位号。"""
    m = re.search(r"\[(\d+)\]", var or "")
    if m:
        return int(m.group(1))
    m = re.fullmatch(r"[A-Za-z_](\d+)", (var or "").strip())
    return int(m.group(1)) if m else None


def _value(var_names: list[str], label: str) -> int | None:
    """图上的标签字符按"变量出现顺序"逐位取值，拼成该输入向量的整数。

    标签不一定是高位在前（K-map 常见 `x[0]x[1]`），所以必须按每个变量的位号落位。
    """
    if len(var_names) != len(label):
        return None
    out = 0
    for var, ch in zip(var_names, label):
        bit = _bit_of(var)
        if bit is None or ch not in "01":
            return None
        if ch == "1":
            out |= 1 << bit
    return out


def _flat_waveform(data: dict) -> str:
    """把时序波形按上升沿展开成"一拍一行"的表（沿前采样值）。"""
    rows = data.get("rows") or []
    signals = data.get("signals") or []
    clock = data.get("clock")
    if not (rows and signals and clock):
        return ""
    ci = signals.index(clock) if clock in signals else -1
    ins = [i for i, s in enumerate(signals) if i != ci]
    lines = ["**按上升沿展开（每行 = 一次 posedge；左边是沿前采样到的值）**", "",
             "| 边沿 | " + " | ".join(signals[i] for i in ins) + " |",
             "| --- | " + " | ".join("---" for _ in ins) + " |"]
    edge = 0
    for r in rows:
        t = r[0]
        vals = r[1:]
        if ci >= 0 and str(vals[ci]).strip() in ("1",):
            edge += 1
            lines.append("| %d (t=%s) | %s |" % (edge, t, " | ".join(str(vals[i]) for i in ins)))
    if edge < 2:
        return ""
    lines.append("")
    lines.append("把上表当成一张真值表：先判断输出是否只取决于当前输入（同样的输入是否总给同样的输出）；"
                 "**有记忆时**输出和次态各写一条 per-state 表达式，逐行核对；不要只凭两行就下结论。")
    return "\n".join(lines)


def _flat_table(kind: str, data: dict) -> str:
    """K-map / 波形表的逐格/逐沿转写，让模型照抄而不是自己解码。"""
    if kind == "waveform":
        return _flat_waveform(data)
    if kind != "kmap":
        return ""
    rows = data.get("rows") or []
    cols = data.get("cols") or []
    cells = data.get("cells") or []
    row_vars = data.get("row_vars") or []
    col_vars = data.get("col_vars") or []
    if not (rows and cols and cells):
        return ""
    lines = ["**逐格展开（已换算成输入向量的十进制索引，直接照抄成 case）**", "",
             "| 索引（十进制 / 二进制） | 值 |", "| --- | --- |"]
    for r, rlabel in enumerate(rows):
        for c, clabel in enumerate(cols):
            try:
                val = cells[r][c]
            except IndexError:
                continue
            rv, cv = _value(row_vars, str(rlabel)), _value(col_vars, str(clabel))
            if rv is None or cv is None:
                lines.append("| 行 %s + 列 %s | %s |" % (rlabel, clabel, val))
                continue
            idx = rv | cv
            lines.append("| %d / 4'b%s | %s |" % (idx, format(idx, "04b"), val))
    lines.append("")
    lines.append("上表的索引就是输入向量的整数值（按每位自己的位号拼好，不是图上印刷顺序），"
                 "逐行写成 `case (x)`，不要化简、不要合并相邻项；don't-care 行按 0 写。")
    return "\n".join(lines)


# ======================================================== 题面是否在描述状态机

_FSM = re.compile(r"\b(fsm|finite[- ]state|state machine|state diagram|state table)\b", re.I)
