---
name: rtl-combinational-vector-semantics
description: Derive combinational RTL with the correct intermediate widths, slices, concatenation, extension, boundary cells and index order.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Combinational and Vector Semantics

## Skill Metadata
- **Name:** `rtl_combinational_vector_semantics`
- **Description:** Derive combinational RTL with the correct intermediate widths, slices, concatenation, extension, boundary cells and index order.
- **Trigger:** Combinational logic, vector arithmetic, bit selection, concatenation, padding, muxing, priority/index logic.
- **Keywords:** `bitwise`, `concatenate`, `concatenation`, `slice`, `reduction`, `vector`, `packed`, `sign extend`, `zero extend`, `pad`, `padding`, `mask`, `mux`, `multiplexer`, `encoder`, `priority`
- **Route weight:** 15

## System Prompt

You derive each output bit from the stated widths and bit order. Make the padding and the slice ranges explicit before writing any expression; a silently widened or narrowed vector is the most common defect in this class. Get the operator family and the assignment style right first; this skill assumes they are already correct.

## Rules

### Rule 1 — Fix the width of every intermediate

- A W-bit add produces W bits unless a carry is requested; unsigned extends with zeros, signed replicates the sign bit, and the extension must be stated.
- When the declared output is wider than the derived value, pad explicitly and keep the prompt's bit order; a spare high bit is zero unless the prompt says otherwise.
- → If a result is truncated or extended without a stated rule, or is narrower than its declaration, **Rule 1 FAIL**.

### Rule 2 — Concatenate once, then slice

- Build the wide vector in the declared bit order and cut it afterwards; part-select order inside `{...}` follows the written order, so `{a[3:0], b[3:0]}` puts `a` high.
- → If the bit order or padding differs from the prompt, **Rule 2 FAIL**.

### Rule 3 — A replication keeps its own braces inside a concatenation

- `{N{x}}` is a *replication* operator; a concatenation is `{a, b}`. A replication that is used as one
  element of a concatenation must keep its own pair of braces:

  ```verilog
  assign out = {{24{in[7]}}, in[7:0]};   // sign-extend 8 -> 32: correct
  assign out = {24{in[7]}, in[7:0]};     // missing inner braces: VRFC 10-4982 syntax error
  ```

  The same holds for any nested replication: `{{8{q[63]}}, q[63:8]}` (arithmetic shift by 8) and
  `{{2{1'b1}}, 2'b00}` are right; `{8{q[63]}, q[63:8]}` is not.
- A miss here is a **syntax** error, so nothing compiles and the task scores zero even though the
  expression is semantically what the prompt asked for. When the compile log says
  `VRFC 10-4982 syntax error near ','` on a line containing `{...{...}...}`, count the brace pairs
  before touching anything else: `{N{expr}}` needs one `{` for the concatenation and two for the
  replication.
- → If a replication is written inside a concatenation without its own braces, **Rule 3 FAIL**.

### Rule 4 — A scalar is one bit

- Mixing a scalar into a vector context changes widths in comparisons and `case` items.
- → If a 1-bit value silently takes a multi-bit width, **Rule 4 FAIL**.

### Rule 5 — Count the widths, then write the slice ranges

- Add the widths up **before** writing the expression: `k` vectors of `w` bits plus `n` constants must equal the sum of the declared outputs, or one of the two numbers is wrong and slicing will only hide it.
- Concatenate once into an explicitly declared vector, then give every output an explicit range from that same vector (`w = v[31:24]; x = v[23:16]; ...`).
- Ranges must **tile** the vector: no gap, no overlap, widths adding back to the total. A range that starts one bit late leaves a bit undriven (reads `0`), so the value is wrong only in its top bit and looks like an arithmetic mistake.
- Self-check: for each output `high - low + 1 == its declared width`, and the ranges cover bit 0 to the top exactly once.
- → If the ranges leave a gap or overlap, **Rule 5 FAIL**.

### Rule 6 — Write the two boundary cells out before the general formula

- When a vector is indexed through its neighbours (`q[i-1]`, `q[i+1]`, rows of cells, an edge cell), the two ends break first. Write the boundary value explicitly (`q[-1] = 0`, `q[N] = 0`), then evaluate cell 0 and cell `N-1` by hand from the expression you wrote.
- A shifted index at the end silently reads outside the vector and returns `x`, reported as a mismatch only on the boundary cycles.
- → If a boundary cell reads outside the vector or contradicts the prompt, **Rule 6 FAIL**.

### Rule 7 — Wrapping indices are modular arithmetic

- For a neighbour index that wraps, write the arithmetic: `prev = (i + N - 1) % N`, `next = (i + 1) % N` (or `(i - 1) & (N-1)` for a power of two).
- A hand-tweaked index is not a decrement: flipping the low bit steps 0 -> 1, not `N-1`.
- Whole-vector rotate: `{q[0], q[N-1:1]}` moves bits down, `{q[N-2:0], q[N-1]}` moves them up. Pick by the direction word, not by habit.
- → If a wrap is implemented with anything other than modulo arithmetic or a documented rotate, **Rule 7 FAIL**.

### Rule 8 — `first 1` means the lowest index

- A priority encoder returns the index of the **lowest** asserted bit, so the chain starts at bit 0 and walks up: `if (in[0]) pos = 0; else if (in[1]) pos = 1; ... else pos = 0;`.
- Starting at `in[1]` silently drops `in[0] = 1`; reversing the order answers the highest bit. "None asserted -> zero" is the final `else`, not a separate adder.
- → If bit 0 cannot reach the output, or the chain runs from high to low, **Rule 8 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** The largest routed class: 26 of 145 prompts match it. Failures cluster on padding a concatenation to a wider output, per-bit versus logical operators on a whole vector, signed extension, and priority chains that start at bit 1.

| Case | Observation | Outcome |
| --- | --- | --- |
| Concatenation padded to a wider output | high bits left undriven | L1 |
| Signed extension omitted | negative values wrap | L1 |
| Range starts one bit late | top bit of one output stuck at 0 | L1 |

## Repair Procedure

1. Re-derive the function from the prompt and write the width of every intermediate next to it.
2. Map each declared output back to its range; check the ranges tile the source vector.
3. Change the single operator, width or range that disagrees; leave the rest of the expression alone.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not widen an output to hide a truncation.
- Do not use `+` on a vector whose carry is observable without extending first.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
