"""判据（judge）：把题面解析数据机械编译成可回放的测试计划，全程无模型参与。

一个计划是 ``(ticks, expected)``：``ticks[i]`` 为 ``(inputs, reset_asserted)``，
``expected[i]`` 是下一拍（组合逻辑为 #1 之后）应有的输出。
对应 trace 里的 ``tool="judge"``，三个阶段：construct（生成计划）→ validate（桩模式
验证测试台可跑）→ verify（真正跑 DUT）。
"""

from __future__ import annotations

import random
import re

KINDS = ("kmap", "table", "waveform", "fsm")
LIMIT = 800


def build(parsed: dict, ports) -> list[tuple[str, list, list, set]]:
    """把解析数据编译成可回放的测试计划：[(kind, ticks, expected, skip)]（judge/construct）。"""
    plans = []
    for kind in KINDS:
        data = parsed.get(kind)
        if not data:
            continue
        plan = _plan(kind, data, ports)
        if plan:
            skip = plan[2] if len(plan) > 2 else set()
            # 第 4 元素（可选）：每拍的期望状态名。状态机判据会带上它，修复阶段据此
            # 把"当前态 → 期望次态"直接摆给模型看，而不是只给输出位。
            notes = plan[3] if len(plan) > 3 else None
            plans.append((kind, plan[0], plan[1], skip, notes))
    return plans


def _plan(kind: str, data: dict, ports):
    """按结构类型分派到具体的计划生成器；生成失败返回 None。"""
    if ports.abstain:
        return None
    if kind == "kmap":
        data = _kmap_table(data)
        return _table_plan(data, ports) if data else None
    if kind == "table":
        return _table_plan(data, ports) or _table_clocked_plan(data, ports)
    if kind == "waveform":
        return _waveform_plan(data, ports) or _waveform_clocked_plan(data, ports)
    return (_fsm_plan(data, ports) or _onehot_plan(data, ports)
            or _nextstate_plan(data, ports))


# ------------------------------------------------------------------ helpers

UNDEFINED = ("x", "z", "-", "?")


def _num(tok: str, base: int = 10) -> int | None:
    """波形表单元格 → 整数（x/z/-/? 视为未定义，返回 None）。"""
    t = (tok or "").strip().lower()
    if not t or t in UNDEFINED:
        return None
    if t.startswith("0x"):
        try:
            return int(t, 16)
        except ValueError:
            return None
    try:
        return int(t, base)
    except ValueError:
        pass
    try:
        return int(t, 16)
    except ValueError:
        return None


def _cell_base(rows) -> int:
    """判断整张波形表的进制：出现 a-f 就按十六进制读，否则十进制。"""
    for row in rows or []:
        for cell in row[1:]:
            t = (cell or "").strip().lower()
            if t.startswith("0x"):
                return 16
            if t and t not in UNDEFINED and re.fullmatch(r"[0-9a-f]+", t) and re.search(r"[a-f]", t):
                return 16
    return 10



def _resolve(name: str, ports):
    """端口名或 `x[3]` → (端口, 位号)；名字大小写不敏感。"""
    widths = dict(ports.inputs)
    if name in widths:
        return name, None
    low = {k.lower(): k for k in widths}
    if name.lower() in low:
        return low[name.lower()], None
    m = re.fullmatch(r"([A-Za-z_]\w*)\[(\d+)\]", name)
    if m and m.group(1) in widths:
        return m.group(1), int(m.group(2))
    if m and m.group(1).lower() in low:
        return low[m.group(1).lower()], int(m.group(2))
    return None


def _port_bit(name: str, ports_list) -> tuple[str, int] | None:
    """位名 `r0` → ('r', 0)；base 本身是端口时才成立。"""
    widths = dict(ports_list)
    if name in widths:
        return None
    m = re.fullmatch(r"([A-Za-z_]\w*?)(\d+)", name)
    if not m:
        return None
    base, k = m.group(1), int(m.group(2))
    if base in widths and k < widths[base]:
        return base, k
    return None


def _cond_ok(vals: dict, cond: dict, ins) -> bool:
    """一个输入向量是否满足这组转移条件（支持 `r0` 这种位条件）。"""
    for k, v in cond.items():
        bit = _port_bit(k, ins)
        if bit is None:
            cur = vals.get(k)
        else:
            cur = (vals.get(bit[0], 0) >> bit[1]) & 1
        if cur != v:
            return False
    return True


def _cond_to_vals(cond: dict, ins) -> dict:
    """把一组条件还原成一个完整的输入向量（位条件折回端口）。"""
    vals = {n: 0 for n in ins}
    bits: dict[str, dict[int, int]] = {}
    for k, v in cond.items():
        bit = _port_bit(k, ins)
        if bit is None:
            vals[k] = int(v)
        else:
            bits.setdefault(bit[0], {})[bit[1]] = int(v)
    for base, bmap in bits.items():
        vals[base] = sum(v << k for k, v in bmap.items())
    return vals


def _moore_expect(values: dict, outs, ports) -> dict | None:
    """某个状态的输出写法 → {输出端口: 值}；`*` 按端口顺序填。"""
    if "*" in values:
        vals = values["*"]
        vals = vals if isinstance(vals, list) else [vals]
        return dict(zip(outs, vals)) if len(vals) == len(outs) else None
    exp = {o: 0 for o in outs}
    for k, v in values.items():
        if k in exp:
            exp[k] = int(v)
            continue
        bit = _port_bit(k, ports.outputs)
        if bit is None:
            return None
        exp[bit[0]] |= (int(v) & 1) << bit[1]
    return exp


def _covers_outputs(keys, outs, ports) -> bool:
    """检查 Moore/转移输出是否覆盖了所有输出端口（含位名形式）。"""
    for o in outs:
        if o in keys:
            continue
        if any((_port_bit(k, ports.outputs) or (None,))[0] == o for k in keys):
            continue
        return False
    return True


def _drive(resolved, values, ports) -> dict | None:
    """把一行的若干字段拼成一拍完整输入向量，并检查每个端口都被驱动、不越位宽。"""
    drive, bits = {}, {}
    for (port, bit), value in zip(resolved, values):
        if bit is None:
            drive[port] = int(value)
        else:
            bits.setdefault(port, {})[bit] = int(value)
    for port, bmap in bits.items():
        if port in drive:
            return None
        drive[port] = sum(v << k for k, v in bmap.items())
    widths = dict(ports.inputs)
    if set(drive) != set(widths) or any(v >= 1 << widths[p] for p, v in drive.items()):
        return None
    return drive


def _clean(ticks, expected):
    """去掉重复拍（同输入必须同期望），并丢掉拍数不足 4 的计划。"""
    seen, out_t, out_e = {}, [], []
    for (drive, rst), exp in zip(ticks, expected):
        key = (tuple(sorted(drive.items())), rst)
        if key in seen:
            if seen[key] != exp:
                return None
            continue
        seen[key] = exp
        out_t.append((drive, rst))
        out_e.append(exp)
    return (out_t, out_e) if len(out_t) >= 4 else None


# -------------------------------------------------------------------- table

def _kmap_table(data: dict) -> dict | None:
    """K-map 网格 → 真值表行（跳过 don't-care 格）。"""
    cols, rows, cells = data["cols"], data["rows"], data["cells"]
    cvars, rvars = data["col_vars"], data["row_vars"]
    if not cvars and not rvars:
        return None
    table = []
    for rlabel, rcells in zip(rows, cells):
        if len(rlabel) != len(rvars):
            return None
        for clabel, cell in zip(cols, rcells):
            if len(clabel) != len(cvars) or cell.lower() in "dxz?-":
                continue
            table.append([int(b) for b in clabel + rlabel] + [int(cell)])
    return {"inputs": list(cvars) + list(rvars), "rows": table}


def _table_plan(data: dict, ports):
    """组合真值表计划：每行一拍，期望值直接查表。"""
    if ports.clock:
        return None
    outs = [n for n, _w in ports.outputs]
    rows = [r for r in (data.get("rows") or []) if None not in r]
    if not outs or not rows:
        return None
    named = data.get("outputs") or []
    if len(outs) > 1 and len(named) > 1:
        return None          # more than one value column: which one belongs to which port?
    cols = data.get("inputs")
    width = len(rows[0]) - 1
    if cols is None:
        # No column names: either one input per port, or one packed vector port.
        if len(ports.inputs) == 1 and ports.inputs[0][1] == width:
            return _packed_plan(rows, ports, outs[0])
        cols = [n for n, _w in ports.inputs]
    if len(cols) != width:
        return None
    resolved = [_resolve(c, ports) for c in cols]
    if any(r is None for r in resolved):
        return None
    ticks, expected, notes = [], [], []
    for row in rows:
        drive = _drive(resolved, row[:-1], ports)
        if drive is None:
            return None
        ticks.append((drive, False))
        expected.append({o: int(row[-1]) for o in outs})
    return _clean(ticks, expected)


def _table_clocked_plan(data: dict, ports):
    """带时钟的触发器表计划：一行一个时钟沿，重复到至少 8 拍。"""
    if not ports.clock or ports.abstain:
        return None
    outs = [n for n, _w in ports.outputs]
    if len(outs) != 1:
        return None
    rows = [r for r in (data.get("rows") or []) if None not in r]
    if not rows:
        return None
    cols = data.get("inputs") or [n for n, _w in ports.inputs]
    resolved = [_resolve(c, ports) for c in cols]
    if any(r is None for r in resolved):
        return None
    ticks, expected, notes = [], [], []
    for _ in range(max(1, (8 + len(rows) - 1) // len(rows))):
        for row in rows:
            drive = _drive(resolved, row[:-1], ports)
            if drive is None:
                return None
            ticks.append((drive, False))
            expected.append({outs[0]: int(row[-1])})
    return (ticks, expected) if len(expected) >= 4 else None


def _packed_plan(rows: list, ports, out_name: str):
    """单一宽输入端口的真值表计划：整行 bit 拼成那个端口的值。"""
    port = ports.inputs[0][0]
    ticks, expected, notes = [], [], []
    for row in rows:
        bits = "".join(str(int(b)) for b in row[:-1])
        ticks.append(({port: int(bits, 2)}, False))
        expected.append({out_name: int(row[-1])})
    return _clean(ticks, expected)


def _waveform_plan(data: dict, ports):
    """组合波形表计划：每行就是一个输入向量与对应输出。"""
    if ports.clock or data.get("clock"):
        return None
    pos = {n: i for i, n in enumerate(data["signals"])}
    ins = [n for n, _w in ports.inputs]
    outs = [n for n, _w in ports.outputs]
    if len(outs) != 1 or any(n not in pos for n in ins + outs):
        return None
    base = _cell_base(data["rows"])
    ticks, expected, notes = [], [], []
    for row in data["rows"]:
        vals = row[1:]
        if any(pos[n] >= len(vals) for n in ins + outs):
            continue
        got = {n: _num(vals[pos[n]], base) for n in ins + outs}
        if any(v is None for v in got.values()):
            continue
        ticks.append(({n: got[n] for n in ins}, False))
        expected.append({outs[0]: got[outs[0]]})
    return _clean(ticks, expected)


# ---------------------------------------------------------------------- fsm

def _path(trans, src: str, dst: str):
    """在状态图里找一条从 src 走到 dst 的输入序列。"""
    if src == dst:
        return []
    seen, queue = {src}, [(src, [])]
    while queue:
        state, path = queue.pop(0)
        for t in trans:
            if t["from"] != state:
                continue
            step = path + [dict(t["cond"])]
            if t["to"] == dst:
                return step
            if t["to"] not in seen:
                seen.add(t["to"])
                queue.append((t["to"], step))
    return None


def _fsm_plan(data: dict, ports):
    """时钟状态机计划：按迁移表遍历全部转移，再用随机输入补足拍数。"""
    if not ports.clock:
        return None
    if any(_state_codes(data, ports, w, _n) for _n, w in ports.inputs):
        return None          # the state is an input port: combinational next-state logic
    ins = [n for n, _w in ports.inputs]
    outs = [n for n, _w in ports.outputs]
    if not outs:
        return None

    trans, moore = [], {}
    for t in data["transitions"]:
        out = _moore_expect(t.get("out") or {}, outs, ports)
        if out is None:
            return None
        trans.append(dict(t, out=out))
    for state, values in (data.get("moore") or {}).items():
        out = _moore_expect(values, outs, ports)
        if out is None:
            return None
        moore[state] = out
    states = data["states"]
    if any(not (k in ins or _port_bit(k, ports.inputs))
           for t in trans for k in t["cond"]):
        return None
    if ins and any(not t["cond"] for t in trans):
        return None          # the parser lost a condition: do not guess
    if moore:
        # A state with no listed output asserts nothing (all-zero), and a missing bit
        # of a vector output is 0 -- both are Moore semantics, not a lost column.
        if not _covers_outputs([k for v in moore.values() for k in v], outs, ports):
            return None
    elif any(not _covers_outputs(list(t["out"]), outs, ports) for t in trans):
        return None

    def step(state, vals):
        for t in trans:
            if t["from"] == state and _cond_ok(vals, t["cond"], ports.inputs):
                return t
        return None

    def out(state, vals):
        if moore:
            return moore.get(state) or {o: 0 for o in outs}
        t = step(state, vals)
        return t["out"] if t else None

    first = data.get("reset_state") or states[0]
    first = first if first in states else states[0]
    events, cur = [], first
    pending = list(trans)
    while pending and len(events) < LIMIT:
        target = pending.pop(0)
        path = _path(trans, cur, target["from"])
        if path is None:
            continue
        for vals in [_cond_to_vals(c, ports.inputs) for c in path + [target["cond"]]]:
            events.append((cur, vals))
            cur = step(cur, vals)["to"]
    for k in range(8):
        for vals in ({n: 0 for n in ins}, {n: 1 for n in ins}, {n: k % 2 for n in ins}):
            if step(cur, vals) is None:
                continue
            events.append((cur, vals))
            cur = step(cur, vals)["to"]
    rng = random.Random(20261021)
    for _ in range(4 * LIMIT):
        if len(events) >= LIMIT:
            break
        if ports.reset and len(events) > 8 and rng.random() < 0.04:
            resume = next((_cond_to_vals(t["cond"], ports.inputs) for t in trans if t["from"] == first), None)
            if resume is not None and out(first, {n: 0 for n in ins}) is not None:
                events.append((None, {}))              # reset tick
                events.append((first, resume))
                cur = step(first, resume)["to"]
                continue
        vals = {n: rng.randint(0, 1) for n in ins}
        if step(cur, vals) is None:
            continue
        events.append((cur, vals))
        cur = step(cur, vals)["to"]

    ticks, expected, notes = [], [], []
    idle = 1 - ports.reset_active
    if ports.reset:
        hold = {n: 0 for n in ins}
        exp = out(first, hold)
        if exp is None:
            return None
        drive = dict(hold, **{ports.reset: ports.reset_active})
        ticks.append((drive, True))
        expected.append({n: int(exp[n]) for n in outs})
    for state, vals in events:
        if state is None:                              # mid-run reset: post-edge = reset state
            exp = out(first, {n: 0 for n in ins})
            if exp is None:
                return None
            drive = {n: 0 for n in ins}
            if ports.reset:
                drive[ports.reset] = ports.reset_active
            ticks.append((drive, True))
            expected.append({n: int(exp[n]) for n in outs})
            notes.append("%s-(reset)" % first)
            continue
        moved = step(state, vals)
        exp = out(moved["to"], vals) if moved else None
        if exp is None:
            break
        drive = {n: int(vals.get(n, 0)) for n in ins}
        if ports.reset:
            drive[ports.reset] = idle
        ticks.append((drive, False))
        expected.append({n: int(exp[n]) for n in outs})
        notes.append("%s->%s" % (state, moved["to"]) if moved else "%s->?" % state)
    return (ticks, expected, set(), notes) if len(expected) >= 8 else None


# ------------------------------------------------------------------ one-hot

_STATE_NAMES = ("state", "y", "q", "s", "cur_state", "current_state", "present_state")


def _state_codes(data: dict, ports, width: int, name: str = "") -> dict | None:
    """状态名 → 该状态在状态端口上的编码值（二进/one-hot/显式标签）。"""
    states = data["states"]
    if not states:
        return None
    if all(re.fullmatch(r"[01]+", s) and len(s) == width for s in states):
        return {s: int(s, 2) for s in states}
    order = {s: i for i, s in enumerate(states)}
    index = data.get("encoding") or {}
    if width == len(states):
        return {s: 1 << order[s] for s in states}            # one-hot
    if width == max(1, (len(states) - 1).bit_length()) and name.lower() in _STATE_NAMES:
        if index and sorted(index) == sorted(states):
            return {s: int(index[s]) for s in states}
        return {s: order[s] for s in states}                 # binary, in stated order
    return None


def _nextstate_plan(data: dict, ports):
    """组合次态逻辑计划：状态是输入端口，次态/Moore 输出是输出端口。"""
    if ports.abstain:
        return None
    states = data.get("states") or []
    if len(states) < 2 or not data.get("transitions"):
        return None
    ins = dict(ports.inputs)
    outs = dict(ports.outputs)
    if not outs:
        return None

    cands = []
    for name, w in ins.items():
        codes = _state_codes(data, ports, w, name)
        if codes:
            pref = 0 if name.lower() in ("state", "y", "q", "cur_state", "current_state") else 1
            cands.append((pref, name, codes, w))
    if not cands:
        return None
    cands.sort(key=lambda c: (c[0], c[1]))
    _pref, sname, codes, sw = cands[0]
    others = [n for n in ins if n != sname]

    next_vec = next((o for o, w in outs.items() if w == sw and len(outs) > 1), None)
    bit_out, moore_out = {}, []
    for o in outs:
        if o == next_vec:
            continue
        m = re.fullmatch(r"[Yy]_?(\d+)", o)
        if m and int(m.group(1)) < sw:
            bit_out[o] = int(m.group(1))
        else:
            moore_out.append(o)
    if next_vec is None and not bit_out:
        return None
    moore = {}
    if moore_out:
        for k, v in (data.get("moore") or {}).items():
            exp = _moore_expect(v, moore_out, ports)
            if exp is None:
                return None
            moore[k] = exp
        if not moore:
            return None

    trans = data["transitions"]
    if any(not (k in ins or _port_bit(k, ins)) for t in trans for k in t["cond"]):
        return None

    def target(state, vals):
        for t in trans:
            if t["from"] == state and _cond_ok(vals, t["cond"], ins):
                return t["to"]
        return None

    combos = [{}]
    for n in others:
        w = ins[n]
        vals = [0, 1] if w == 1 else [0, 1, (1 << w) - 1]
        combos = [dict(c, **{n: v}) for c in combos for v in vals]
        if len(combos) > 64:
            return None

    def emit(drive, nxt_codes, state):
        """nxt_codes: the states the port value selects (OR-form when several)."""
        exp = {}
        word = 0
        for code in nxt_codes:
            word |= code
        if next_vec is not None:
            exp[next_vec] = word
        for o, k in bit_out.items():
            exp[o] = (word >> k) & 1
        for o in moore_out:
            exp[o] = int((moore.get(state) or {}).get(o, 0))
        ticks.append((drive, False))
        expected.append(exp)

    onehot = sw == len(states) and not moore_out
    ticks, expected, notes = [], [], []
    for state, code in codes.items():
        for extra in combos:
            drive = dict(extra, **{sname: code})
            nxt = target(state, drive)
            if nxt is None:
                continue
            emit(drive, [codes[nxt]], state)
    if onehot:
        # A one-hot port is defined for every value: several bits may be high at once and
        # the next-state bits are the OR of the contributions of the active states.  That
        # is what the reference implements, so it must be checked too.
        by_index = {codes[s]: s for s in states}
        ticks, expected, notes = [], [], []
        for value in range(1 << sw):
            active = [s for c, s in by_index.items() if value & c]
            for extra in combos:
                drive = dict(extra, **{sname: value})
                wins = [codes[target(s, drive)] for s in active if target(s, drive)]
                if not wins:
                    continue
                emit(drive, wins, active[0] if len(active) == 1 else "")
    clean = _clean(ticks, expected)
    return clean if clean and len(clean[1]) >= 8 else None


def _onehot_plan(data: dict, ports):
    """组合 one-hot 计划：`state` 是宽输入，多个位可同时为高，按 OR 语义判。"""
    if ports.clock or ports.abstain:
        return None
    states = data["states"]
    n = len(states)
    if n < 2:
        return None
    index = data.get("encoding") or {}
    if sorted(index) != sorted(states):
        index = {s: i for i, s in enumerate(states)}
    ins = [n_ for n_, _w in ports.inputs]
    outs = [n_ for n_, _w in ports.outputs]

    state_in = next((n_ for n_, w in ports.inputs if n_ == "state" and w == n), None)
    if state_in is None:
        return None
    vector = next((n_ for n_, w in ports.outputs if w == n), None)
    bit_out = {}
    if vector is None:
        bit_out = {s: s + "_next" for s in states if s + "_next" in outs}
        if not bit_out:
            return None
    used = {vector} if vector else set(bit_out.values())
    moore_outs = [n_ for n_ in outs if n_ not in used]
    moore = data.get("moore") or {}
    if any(k not in ins for t in data["transitions"] for k in t["cond"]):
        return None
    trans_by: dict[str, list] = {}
    for t in data["transitions"]:
        trans_by.setdefault(t["from"], []).append(t)

    def target(state: str, vals: dict) -> str | None:
        for t in trans_by.get(state, []):
            if all(vals.get(k) == v for k, v in t["cond"].items()):
                return t["to"]
        return None

    def per_state(state: str) -> dict | None:
        values = moore.get(state) or {}
        star = values.get("*")
        if star is not None:
            vals = star if isinstance(star, list) else [star]
            return dict(zip(moore_outs, vals)) if len(vals) == len(moore_outs) else None
        return {n_: int(values.get(n_, 0)) for n_ in moore_outs}

    def expect(active: list, vals: dict) -> dict | None:
        next_names = [vector] if vector else list(bit_out.values())
        exp = {name: 0 for name in next_names + moore_outs}
        for s in active:
            to = target(s, vals)
            if to is None:
                continue
            if vector:
                exp[vector] |= 1 << index[to]
            elif to in bit_out:            # not every state needs a *_next port
                exp[bit_out[to]] = 1
        for s in active:
            per = per_state(s)
            if per is None:
                return None
            for k, v in per.items():
                exp[k] = exp.get(k, 0) | int(v)
        return exp

    vectors: list[dict] = []
    for t in data["transitions"]:
        vectors.append(dict(t["cond"]))
    vectors.append({n_: 0 for n_ in ins})
    vectors.append({n_: 1 for n_ in ins})
    uniq: list[dict] = []
    for values in vectors:
        full = {n_: int(values.get(n_, 0)) for n_ in ins if n_ != state_in}
        if full not in uniq:
            uniq.append(full)

    ticks, expected, notes = [], [], []

    def emit(active: list, vals: dict) -> bool:
        exp = expect(active, vals)
        if exp is None:
            return False
        drive = dict(vals, **{state_in: sum(1 << index[s] for s in active)})
        ticks.append((drive, False))
        expected.append(exp)
        return True

    if not emit([], {n_: 0 for n_ in ins if n_ != state_in}):
        return None
    for state in states:
        for vals in uniq:
            if not emit([state], vals):
                return None
    for i in range(n - 1):
        for vals in uniq:
            emit([states[i], states[i + 1]], vals)
    return _clean(ticks, expected) if len(expected) >= 8 else None


# ------------------------------------- clocked waveform -> derived machine

def _waveform_clocked_plan(data: dict, ports):
    """时钟波形表计划：先从表反推出状态机，再按状态机随机游走。"""
    if not ports.clock:
        return None
    signals = data.get("signals") or []
    if data.get("clock") not in signals:
        return None
    pos = {n: i for i, n in enumerate(signals)}
    ins = [n for n, _w in ports.inputs]
    outs = [n for n, _w in ports.outputs]
    if not ins or not outs or any(n not in pos for n in ins + outs):
        return None

    base = _cell_base(data.get("rows") or [])

    def val(row, name):
        return _num(row[1 + pos[name]], base)

    edges = []
    prev_clk = None
    for row in data.get("rows") or []:
        clk = row[1 + pos[data["clock"]]]
        rising, prev_clk = (clk == "1" and prev_clk != "1"), clk
        if not rising:
            continue
        drive = {n: val(row, n) for n in ins}
        out = {o: val(row, o) for o in outs}
        if None in drive.values() or None in out.values():
            continue
        edges.append((drive, out))
    if len(edges) < 6:
        return None

    def key(drive, state, name):
        return (tuple(drive[n] for n in ins), state.get(name))

    for cand in outs:
        nxt, comb, ok = {}, {}, True
        for (drive, out), (_d2, out2) in zip(edges, edges[1:]):
            k = key(drive, out, cand)
            if nxt.get(k, out2[cand]) != out2[cand]:
                ok = False
                break
            nxt[k] = out2[cand]
            others = tuple(out[o] for o in outs if o != cand)
            if comb.get(k, others) != others:
                ok = False
                break
            comb[k] = others
        if not ok or len(nxt) < 3:
            continue
        # 从表里观察到的状态出发，在推导出的机器上随机游走
        rng = random.Random(20261026)
        state = edges[0][1][cand]
        ticks, expected, notes = [], [], []
        for _ in range(LIMIT // 4):
            choices = [k for k in nxt if k[1] == state]
            if not choices:
                break
            k = rng.choice(choices)
            drive = {n: k[0][i] for i, n in enumerate(ins)}
            nxt_state = nxt[k]
            # 组合输出是"沿后状态 + 当拍输入"的函数，查表要用新状态
            ck = (k[0], nxt_state)
            if ck not in comb:
                break
            ticks.append((drive, False))
            exp = dict(zip([o for o in outs if o != cand], comb[ck]))
            exp[cand] = nxt_state
            expected.append(exp)
            state = nxt_state
        if len(ticks) < 40:
            continue
        return ticks, expected, {0}
    # The sampled machine is too sparse to walk (one state, one repeated input).
    # Fall back to the table's own stimulus read as transitions: drive the inputs
    # of edge i, compare the outputs of edge i+1.  The first two edges are driven
    # but not compared -- a circuit without a reset has no defined state there.
    return _waveform_replay(edges, ins, outs)


def _waveform_replay(edges, ins, outs):
    """直接用波形表回放（不推状态机）：只适合纯组合表。"""
    if len(edges) < 6:
        return None
    n = len(edges) - 1
    ticks = [(dict(edges[i][0]), False) for i in range(n)]
    expected = [{o: edges[i + 1][1][o] for o in outs} for i in range(n)]
    return ticks, expected, {0, 1}
