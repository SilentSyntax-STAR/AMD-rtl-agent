---
name: rtl-fsm-state-semantics
description: Derive states, encoding, transitions and Moore or Mealy outputs from prose with exact cycle numbers.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: FSM State Semantics

## Skill Metadata
- **Name:** `rtl_fsm_state_semantics`
- **Description:** Derive states, encoding, transitions and Moore or Mealy outputs from prose with exact cycle numbers.
- **Trigger:** A finite state machine described in prose, a state diagram or a next-state table.
- **Parses:** `fsm`
- **Keywords:** `fsm`, `state machine`, `state diagram`, `state table`, `transition`, `next state`, `moore`, `mealy`, `one-hot`, `state encoding`
- **Route weight:** 20
- **Reference:** `moore_mealy_skeletons.md`

## System Prompt

Tabulate the machine before coding: every state, every input condition, and the cycle number of every output. Two things decide most failures here: whether the output line reads the state (Moore) or the state and the input (Mealy), and whether a cycle that publishes a result is also the cycle that samples the next one. This skill owns the state graph itself.

## Pre-Code Checks

Answer these six before writing the module; each one is a failure in this class, and each one is
cheap to get right *before* the always block exists.

1. **Cycle table.** Write `output | asserted in state | trigger state | offset`. An offset other
   than the one the prompt's sentence names (usually "the cycle after") is the defect this table
   exists to catch.
2. **A pulse cycle does not sample.** A state entered unconditionally that carries a one-cycle
   pulse must have a fixed successor and must not branch on a data input - write `next = <first
   sampling state>;`, never `next = <input> ? <a> : <b>;`. Reading the input during the pulse starts
   the next window one cycle early, and every later sample is shifted with it. Check the sentence's
   "**then**": everything before it is the pulse phase, the state after it is the first one allowed
   to test the data input.
3. **Outputs decode condition-met states only.** If the state that asserts the output is also the
   state that counts the pattern, the output is one cycle early: the count state must transition
   into a dedicated publication state on the terminating sample, and the output must decode that
   publication state.
4. **Width after the state list is final.** `2^W >= N`; adding a publication or recovery state
   usually changes `W` (a count of 8..16 states needs four bits, not three).
5. **Threshold arithmetic.** "more than N cycles" triggers at count N+1, "at least N" at N, and the
   comparison reads the counter value **at the decision edge** (the value before that edge's
   assignment). Write the number for both N and N+1 before choosing.
6. **Direction and recovery words.** For a shift, name where the first bit lands (`{in, q[W-1:1]}`
   is LSB first). For a frame, name the recovery state and check that the completion output cannot
   assert on it.


## Rules

### Rule 1 — Decide Moore or Mealy before anything else

- Read the prompt and answer one question first: does it mark outputs on states (`Moore`, outputs drawn inside the states) or on transitions (`Mealy`, outputs drawn on the arcs)?
- Moore: the output expression may contain **only** the registered state, so the line that drives it must not mention an input port. Mealy: it may also contain the current input.
- If the prompt says `Moore` and you feel the output needs the current input, the state is under-specified: fold the information the input would carry into the state (carry, phase, direction), or let the state hold the output value - pick the encoding so that `z = (state == S_ON)`. Do not switch to Mealy and do not keep a half-state.
- The two skeletons are in `reference/moore_mealy_skeletons.md`; use the standard Moore skeleton and stay with it.
- → If the output depends on the current input under a Moore spec, or only on the state under a Mealy spec, **Rule 1 FAIL**.

### Rule 2 — The output line is a decode of `state`, never a second register

- `assign z = (state == C);` - combinational, decoded from `state`. Never register it (`z_r <= ...`) and never decode `next`: `next` is the *following* state, so such a flag fires one cycle early and is not even a resettable output. Either mistake publishes the output one cycle off, which is indistinguishable from a wrong state table in the log.
- **A "permanent" output is a state too.** `maintain g = 1 permanently (until reset)` and `stays 1 until reset` are states you stay in, not latches you set; keep the output a decode of `state` and let the transition map hold the permanence.
- If the prompt says an output is asserted **the cycle after** a condition, that cycle is a state whose own decode is the output - fold the condition into the state list rather than adding a pipeline register.
- → If the output is registered, decoded from `next`, or an input appears in the output line, **Rule 2 FAIL**.
- A registered pulse (`done <= (state == DONE);`) is the same defect with a delay: it appears one cycle after the state, so every event is acknowledged late by exactly one clock.

### Rule 3 — Size the state

- Count the states and use `ceil(log2 n)` bits unless the prompt asks for one-hot; take bit order from the prompt.
- Write the count and the width next to the state list (`N states -> W = ceil(log2 N)`), and re-check after the list is final: `2^W >= N` must hold. A state added later overflows the declared width silently - five states in a 2-bit register alias state 0 and the machine jumps back to reset. If a `localparam` value is `>= 2^W`, the width is wrong.
- → If a state the prompt implies is missing, or a state value overflows the declared width, **Rule 3 FAIL**.

### Rule 4 — Tabulate every transition

- `old state | input | next state | post-edge outputs`, covering every state and every specified input; hits and self-loops explicit; no invented states.
- → If a specified input condition has no row, **Rule 4 FAIL**.

### Rule 5 — The result cycle is the cycle after the final sample

- If the k-th sample is taken in state `X` and the output is published in state `Y`, then `X`'s transition goes to `Y` directly: the output cycle is `trigger + k`, so the state that consumes sample k has the output state as its successor - **nothing in between**. One extra intermediate state pushes every later output one cycle late.
- A state that carries a one-cycle pulse transitions unconditionally: its successor is fixed by the prompt and it must **not** branch on the data input. Branching there merges two phases into one cycle and shifts every later sample. The recurring shape: the prompt wants a one-cycle output and *then* the monitor to start; testing the data input in the state that asserts that output counts the pulse-cycle input as the first sample of the next window, so the window (and every window after it) fires one cycle early. The pulse state's successor is unconditional.
- Decoding the output in the sampling state (`assign done = (state == STOP) & in;`) is one cycle early; every transaction is then off by one.
- → If an output appears k-1 or k+1 edges after its event, **Rule 5 FAIL**.

### Rule 6 — A state followed by "and so on" must read the input on its way out

- When the prompt says the machine keeps watching (another window, the next frame, "the next three cycles"),
  the state that publishes the result is followed immediately by new data. Its transition must therefore read
  the input: it goes to the first sampling state when the next event has already begun and to the idle state
  only when it has not.
- A constant next state (`DONE: state <= IDLE;`) is only correct for a hold/terminal state. Anywhere else it
  spends a cycle that consumes nothing, so the first window passes and every later one is shifted by one.
- → If a state that can be followed by new data leaves on a constant next state, **Rule 6 FAIL**.

### Rule 7 — A success output needs its own state, entered only when the condition held

- Never decode `done` / `z` / `match` from a state that is entered unconditionally, and never from a state that also serves the retry or wait path - a stop-bit checker that opens the same state for a bad stop bit publishes success on a failure.
- The same rule covers a *counting* state: decoding `out = (state == <count reached>)` asserts while the machine is still waiting for the terminating bit, and it asserts whichever value arrives. Give each published condition its own state, entered only by the sample that completes it, and decode the output from that state.
- Add the result state, enter it only from the sample that satisfies the condition, and let the failure path wait in its own state until the recovery sample the prompt names.
- → If a success output can be asserted after a failed condition, **Rule 7 FAIL**.

### Rule 8 — History goes into the state

- If the same input needs different behaviour depending on the past, encode that history in the state or an explicit register.
- → If the design depends on an input value it no longer holds, **Rule 8 FAIL**.
- For a pattern matcher the state is **the longest prefix of the pattern that is a suffix of the input consumed so
  far** - not the number of bits accepted in the current attempt. On every partial mismatch the fallback is the
  longest such suffix, which can be longer than one bit when the pattern overlaps itself; derive it from a table,
  not from intuition.

### Rule 9 — Write the cycle numbers down

- Trigger cycle, the cycle each output appears in (trigger + k from a quoted sentence), the first cycle of the next transaction.
- → If the cycle number is not written before coding, **Rule 9 FAIL**.

### Rule 10 — One-hot next-state logic is an OR of sources

- Recipe: `assign Yk = (y[s1] & c1) | (y[s2] & c2) | ...;` - one term per source state, grouped by destination. Example shape: `assign Y3 = (y[1] | y[2] | y[4] | y[5]) & ~w;`.
- Do **not** express it as `case (y) ... next = ...` followed by `assign Yk = next[k];`: the bench drives combinations that are not one-hot, and only the OR form is defined there. The case form returns the reset state for them and is reported as a mismatch on every illegal row.
- → If a next-state bit is produced through a `case` over the state vector, **Rule 10 FAIL**.
- **One-hot next state is the union of the target states**, and a state whose every listed transition points
  at itself is **held unconditionally**: for `B --x=0--> B` and `B --x=1--> B` the equation is `B_next = B`,
  with no dependence on `x` at all. Reading those two rows as "B leaves when x is 1" inverts the machine.
- A one-hot encoding that can become `0` bits set or `2` bits set is already wrong: the next cycle then starts
  from an illegal state and every following output is garbage, so the mismatch count is large and its first
  occurrence is one cycle after the bad transition.

### Rule 11 — A next-state bit is a table lookup, not a hand-minimised expression

- When an output is named `*_next` or is described as "the next value of `y[k]`", the deliverable is
  the **table**, not a minimised boolean: write `state × input -> next state` for every row, then
  emit it as `case (state)` (or one OR term per row for one-hot input). A 12-row table hand-minimised
  into an expression cannot be checked by eye, and a single wrong cell shows up as a handful of
  mismatches out of a hundred rather than as an obvious failure.
- The same applies to `state`-shaped outputs: when the module already receives `state` as an input
  (or keeps it as a register), drive the output from that signal directly instead of decoding it again.
- → If a next-state output was written as a hand-minimised boolean, or a `state` output is re-derived
  from itself, **Rule 11 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** The dominant class: FSM prompts matched 40 of 145 and cycle-timing prompts 59. Failures repeat four shapes - window boundary off by one, Moore versus Mealy publication one cycle late, overlap handling, and byte framing in a serial controller. The window and priority-chain rules are out of scope here: their trigger is a stream, not a state graph. This skill keeps the state graph, the Moore/Mealy contract and the result-cycle placement.

| Case | Observation | Outcome |
| --- | --- | ---: |
| Window boundary off by one | output one cycle early | L1 |
| Moore output implemented as Mealy | output follows the input | L1 |
| Self-loop missing | machine leaves a state it should hold | L1 |
| Reset in every state, back-to-back transactions | 0 mismatches | L2 |

## Repair Procedure

1. Write the state table from the prompt again; do not patch the previous table.
2. Compare the failing cycle with the table row that should produce it.
3. Fix one row or one output decode per attempt.
4. Before returning, run the prompt's own example through your state table (state, input, next, output) - one full transaction plus the first cycle of the next. A row that disagrees is a wrong table, not a wrong sentence.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not add states the prompt does not describe.
- Do not register an already-registered output to "make it stable".
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
