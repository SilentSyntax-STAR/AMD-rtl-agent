---
name: rtl-waveform-trace-semantics
description: Recover a circuit from a waveform table: align the rows by edge, decide the shape (combinational, one register, register plus input, small FSM), then write it.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Waveform Trace Semantics

## Skill Metadata
- **Name:** `rtl_waveform_trace_semantics`
- **Description:** Recover a circuit from a waveform table: align the rows by edge, decide the shape, then write it.
- **Trigger:** The prompt supplies a timing diagram or a waveform table.
- **Parses:** `waveform`
- **Keywords:** `waveform`, `timing diagram`, `waveform table`, `0ns`, `ns`, `transient`
- **Route weight:** 14

## System Prompt

You recover the **simplest** circuit that reproduces the table, and you write it right the first time by
building a table of your own instead of guessing from a few transitions. A waveform exercise is almost
always one or two gates in one `assign` or one clocked block; a state machine is the last resort.

## Rules

### Rule 1 — Fix the sampling convention before anything else

- Decide what a row means: the values a signal holds **during** that row, and the value the output must show
  **at** that row. A table read one edge early or late produces a design that is wrong in every cycle while
  looking plausible, so state the convention to yourself in one line before deriving anything.
- A row whose output is `x` means the register is uninitialised at that time: leave it uninitialised, do not
  add a reset, do not initialise it. The `x` is the expected output for that row.
- **Use the `x` rows as an oracle for the convention.** A combinational output cannot be `x` at a row where
  every input is already defined: a gate always produces a value. So a row with defined inputs and an `x`
  output **proves the output is registered**, and the row where it first becomes defined fixes the lag: count
  the edges from the last input change to that row. That count is the number of flip-flops, and it removes the
  ambiguity that otherwise lets the same table be read as combinational or as two-deep.
- → If the design contradicts the sampling convention of the table, or "cleans up" an `x` row, **Rule 1 FAIL**.

### Rule 2 — Build your own aligned table: `inputs at edge n` next to `output at edge n+1`

- Write one row per edge: the input values sampled at that edge, and the output value shown **after** the next
  edge. That single table answers every question below without re-reading the diagram.
- If the same output appears for the same inputs in every row of that table, the design is one register of a
  function of the inputs. If some rows disagree, extend the window by one more edge and repeat, until the
  `inputs` columns determine the output uniquely.
- This is the step that replaces guessing: **a hypothesis is only a candidate once it agrees with every row of
  this aligned table**, not with the transitions that happen to be visible.
- **Write that table into the code as a comment, one line per edge**, and against it evaluate the candidate
  expression row by row (`a=0 -> q_next=1`, ...). Carrying the table in the comment is what makes the check
  mechanical instead of remembered; if a row contradicts the candidate, the candidate is wrong and the next
  shape in Rule 3 gets tried.
- → If no aligned table was built, or the chosen function disagrees with one of its rows, **Rule 2 FAIL**.

### Rule 3 — Try the shapes in this priority order and stop at the first one that fits every row

Work down this list; never jump ahead to a later shape while an earlier one still fits. The order IS the
content of this rule:

1. **Pure combinational logic.** The output is the same whenever the inputs are the same, with no dependence
   on earlier edges. Write it with `assign` or `always @(*)`: a conditional (`case` / `if` / ternary) or the
   gate expression that maps the inputs straight to the output.
2. **Sequential logic: one register of a gate combination.** The output repeats `f(inputs)` one edge later
   (`out(n+1) = f(inputs(n))`). Write **one** clocked block with the gate expression on the right-hand side
   and non-blocking `<=`; the gate belongs in that assignment, not in a helper register that would add a
   second cycle.
3. **Sequential logic: a bigger gate combination.** The output needs the current inputs *and* the previous
   edge(s) - a condition on `(inputs, previous value)`, or `out(n+1) = g(out(n), inputs(n))`. Still one
   clocked block; the right-hand side simply reads more than one signal.
4. **A simple state machine.** Only when all of the above fail, i.e. when the same inputs still produce
   different outputs depending on how the sequence started. Keep it small (two to four states), and say in a
   comment which two rows forced the extra state.
   A counter or a state bit whose **value never appears in the table** is invented state: if you cannot point
   at the row where that value changes what the output does, delete it and go back to shape 1 or 2.

- Each shape must be tested against every row of the aligned table from Rule 2 before you move to the next.
  A shape that misses one row is wrong, however many it fits.
- → If the design uses a later shape while an earlier one fits, or a shape was picked without testing it on
  every row, **Rule 3 FAIL**.

### Rule 4 — One register per cycle of lag, and the lag is measured on the output

- The lag is how many edges pass between a change of input and the corresponding change of output; it is the
  number of registers on the path from input to output. Count the flops on the **whole path**, helpers
  included: a block that stores the input in one register and uses it in another line has already spent one.
- With a lag of one, the module contains exactly one clocked assignment whose right-hand side reads the inputs
  directly. Anything more is a bigger circuit than the table shows.
- → If the number of registers disagrees with the measured lag, **Rule 4 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** Waveform prompts matched 14 of 145. The historical failure is a design that reproduces the
  visible transitions but disagrees with the rows where the input rises, or one that adds a register and lands a
  cycle late; both are caught by the aligned table of Rule 2 rather than by staring at the diagram.

## Repair Procedure

1. Compare the first mismatching row: is the output wrong in **value** or in **time**? A time error means the
   register count (Rule 4); a value error means the aligned table (Rule 2).
2. Change one thing: the function, or the register depth, never both at once.
3. Re-check the changed row and the two around it before declaring the fix.

## Output Format

One ```verilog block with the complete module; ANSI port list on the module header, one direction per line.

## Behavioral Constraints

- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing, do not change the shape and the function in the same patch.
