---
name: rtl-sequential-logic-discipline
description: Which registers carry a reset and which must keep their history, per-register reset values, control order, and the register depth behind "the cycle after".
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Sequential Logic Discipline

## Skill Metadata
- **Name:** `rtl_sequential_logic_discipline`
- **Description:** Which registers carry a reset and which must keep their history, per-register reset values, control order, and the register depth behind "the cycle after".
- **Trigger:** Any clocked design where the reset scope or the register depth decides correctness. Edge direction and reset polarity are settled before this skill applies.
- **Log signatures:** `VRFC 10-1280 procedural assignment to a non-register`
- **Keywords:** `reset`, `resetn`, `areset`, `sreset`, `active-low`, `active low`, `active-high`, `active high`, `asynchronous`, `synchronous reset`, `posedge`, `negedge`, `non-blocking`, `blocking assignment`, `clock`, `rst`, `rstn`
- **Route weight:** 18

## System Prompt

You get the reset scope right before the behaviour: which registers are observable before they are written (they need a reset with the prompt's value) and which carry history that must survive a reset. A design with the right algorithm and a history register cleared by reset fails on the first comparison after release, which reads as "wrong from cycle 0" in the log. Assignment discipline (non-blocking in clocked blocks) is assumed to be already correct.

## Rules

### Rule 1 — Which registers need a reset

- Those whose value can be *observed before it is written*: the state register, sticky/latched outputs ("remains 1 until reset"), counters that must start from a known value, and any array the prompt says is initialized (loop over the entries).
- Expand a named value to a number before writing the branch: an enumerated name in the prompt must be resolved to its bit pattern (from the prompt, not from memory), and "all ones" is `{W{1'b1}}`.
- Never invent a power-up value: `initial` is not a reset, and an unspecified value stays unspecified.
- → If an observable state element is left unreset, or a value is invented, **Rule 1 FAIL**.

### Rule 2 — Which registers must not be reset

- Pure data-path and history registers that merely mirror an input, or carry a value that is always overwritten before use: `prev_in` / `last_val` used for edge or change detection, pipeline stages, the shift register of a delay line.
- Resetting them is not harmless: if history is cleared while reset is asserted, the first comparison after release is made against the reset value instead of the real previous input, so a `1 -> 0` change at the reset boundary is missed (or a false one is produced). A history register must keep sampling **while reset is asserted**.
- **Decide with one question.** "If the design is reset and released, is this register's old value still needed to decide the first output?" Yes -> it must not be reset (or must be loaded during reset); No -> it may be reset, with the prompt's value.
- → If a needed history register is cleared by reset, **Rule 2 FAIL**.

### Rule 3 — Control order per register

- Reset first, then load/enable/shift, then count. Only an asynchronous reset may change state without a clock; a synchronous design holds until the edge.
- → If a design resets without the clock while claiming to be synchronous, **Rule 3 FAIL**.

### Rule 4 — "the cycle after" means exactly one register stage

- When an output appears **k cycles after** an event (`the cycle after`, `one cycle later`, `registered`), compute the condition and register it **exactly k times**. For k=1: `always @(posedge clk) begin d <= in; pulse <= in & ~d; end` gives the pulse one edge after the change.
- The two mistakes are symmetric: `assign pulse = in & ~d;` is **k=0** (one edge early), and chaining a second register is **k=2** (one edge late). Neither is "more correct" — both contradict the stated latency.
- A sticky output ("remains 1 until reset") is not a fixed k, so do not apply this count to it.
- Self-check: count the edges from one input change to the first cycle the output is 1; then repeat on a second change to be sure the stage is not skipped.
- → If the output appears k-1, k+1 or k+2 edges after the event, **Rule 4 FAIL**.
- **"The output is set the cycle after X" means the output is a register.** The condition is evaluated on the
  edge and the result appears on the next cycle - `always @(posedge clk) y <= cond;`. Writing `assign y = cond;`
  computes it one cycle early: the design compiles, all widths are right, and the mismatch list is shifted by
  exactly one cycle on every sample.
- The same sentence used for an *input* means a register on that input (`x_d <= x;`), and for a *command* means
  the command takes effect on the following edge - in all three readings it costs one register stage.

### Rule 5 — No reset port: the initial value comes from the declaration

- When the prompt has **no reset input** but states an initial condition, the only place that value can live is the declaration: `reg [2:0] s = 3'b000;`, `reg [1:0] state = 2'd0;` — for every register observable before it is first written, the state register above all.
- Do **not** add a reset port the prompt does not list (an extra port is an interface failure and scores zero), and do not use `initial begin ... end` with delays. A declaration initializer is the synthesizable form and is what the bench sees at time 0.
- Without it the register holds `x` for the first cycles: functionally right, and it fails every comparison up to the first full write.
- → If a design has no reset port, needs an initial value, and an observable register is declared without one, **Rule 5 FAIL**.

### Rule 6 — An asynchronous reset carries its own edge keyword

- `always @(posedge clk or areset)` **compiles and never triggers**: a level-sensitive name in an
  edge-event list is not a reset event, so `q` never resets in simulation even though the code looks
  right. Write the edge: `always @(posedge clk or posedge areset)` for active-high,
  `or negedge resetn` for active-low.
- The reset branch still has to test the level (`if (areset) ... else ...`), and it stays first.
- → If the sensitivity list contains a bare reset name, **Rule 6 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** 66 of the 145 prompts are clocked and 44 of those carry a reset port: 15 asynchronous, 29 synchronous. When the prompt stays silent the design defaults to synchronous; using the asynchronous form against a synchronous reference fails every sample of that task.

| Case | Observation | Outcome |
| --- | --- | --- |
| Silent reset implemented as asynchronous | state changes between edges | L1 |
| Array left unreset | X propagates from entry 0 | L1 |
| Named value taken literally | enumerated value initialised to the wrong bit pattern | L1 |
| History register cleared by reset | first change after release missed | L1 |

## Repair Procedure

1. Decide the per-register reset value; write it down register by register.
2. For every register, answer the Rule 2 question before adding a reset to it.
3. If the design resets between edges on a synchronous spec, make it edge-triggered or remove it from the sensitivity list.
4. If an array is unreset, add the loop and the named value.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not use `initial` as a reset.
- Do not mix synchronous and asynchronous forms in one design.
- Do not remove `reg` from an output driven by an `always` block.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
