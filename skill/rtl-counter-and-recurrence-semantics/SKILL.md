---
name: rtl-counter-and-recurrence-semantics
description: Counters, timers, BCD cascades, LFSRs and neighbourhood recurrences with the exact start value, terminal value, carry chain and bit mapping.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Counter and Recurrence Semantics

## Skill Metadata
- **Name:** `rtl_counter_and_recurrence_semantics`
- **Description:** Counters, timers, BCD cascades, LFSRs and neighbourhood recurrences with the exact start value, terminal value, carry chain and bit mapping.
- **Trigger:** A value recomputed from itself on every edge: counter, timer, BCD digit chain, LFSR, cellular automaton.
- **Keywords:** `counter`, `count`, `count_ena`, `timer`, `wrap`, `bcd`, `decimal`, `tick`, `increment`, `decrement`, `gray`, `lfsr`, `taps`, `polynomial`, `cellular`, `neighborhood`, `recurrence`
- **Route weight:** 17
- **Reference:** `bcd_cascade.md`, `lfsr_templates.md`

## System Prompt

Write the count contract as numbers before coding, then update the whole register from its old value on every edge. Two things decide the grade: whether the boundary is counted once or twice, and whether a carry chain uses the chain enable or only the neighbour. A register that shifts a value in (`history`, `prev_in`) is not a counter and is out of scope here.

## Rules

### Rule 1 — State the contract

- Start or load value, direction, enable/hold, legal range and the terminal action (wrap, saturate, stop, reload); every number copied from the prompt.
- → If the terminal action is unspecified, **Rule 1 FAIL**.

### Rule 2 — Remove the off-by-one

- Write both candidate sequences (N and N+1 edges) for each boundary and pick one by a quoted sentence: is the trigger edge counted, is the flag at the terminal value or one cycle later, what does the stored value mean before the edge.
- Pattern ("more than N cycles"): the trigger sits at count N+1 measured at the decision edge. Two consistent pairs are (saturate at N, compare `>= N`) and (saturate at N+1, compare `> N`); mixing them - saturating at N+1 while comparing `>= N` - shifts the boundary to N+2. "At least N" is one lower than "more than N". Substitute the prompt's N, write both numbers down, then choose.
- **"more than N cycles" triggers at N+1, "at least N" at N.** Then check the value the comparison actually sees: a counter that increments on entry holds `k-1` during the k-th cycle, so `if (count > N)` with an entry-incrementing counter fires at cycle N+2 - one late. Write the counter value at the decision edge for both k=N and k=N+1 before choosing `>` or `>=`.
- Saturation and comparison must agree: a counter saturating at `N+1` compared with `> N` needs one more entry-increment than the same counter compared with `>= N`. Pick the pair (`saturate at N`, `compare >= N`) or (`saturate at N+1`, `compare > N`) and write both numbers down.
- → If the edge count is not decided, **Rule 2 FAIL**.

### Rule 3 — Carries come from old values

- A higher digit or word advances from the value **before** this edge; comparisons use the old value and the update is non-blocking, so the chain never reads a value it is updating in the same cycle.
- → If a carry reads a value updated on the same edge, **Rule 3 FAIL**.

### Rule 4 — Order the controls per register

- Reset, then load, then enable, then count; never invent a global priority the prompt did not state. Two independent enables are mutually exclusive unless the prompt says otherwise.
- → If two controls get an invented priority, **Rule 4 FAIL**.

### Rule 5 — A BCD cascade is a chain from the lowest digit

- Each digit's enable is "at terminal AND the chain enable of the digit below"; the chain never tests only its immediate neighbour and never tests the digit above. The enables are combinational decodes of the current value - never registered, because a registered enable is the carry of the previous cycle.
- Template and generalisation notes: `reference/bcd_cascade.md`.
- → If a digit advances on anything other than "chain enable and this digit at terminal", **Rule 5 FAIL**.

### Rule 6 — LFSR: write the bit mapping before the code

- Decide the form (Galois/Fibonacci) and write `q_next[i]` for every `i` as a comment, then code it. A tap position names the bit that **receives** the XOR, and its source is the bit that shifted into that slot.
- Templates for both forms: `reference/lfsr_templates.md`.
- → If the mapping is not written down, or a tap XORs the feedback into a bit other than its landing bit, **Rule 6 FAIL**.

### Rule 7 — Neighbourhood rules read old neighbours

- A cellular automaton, a shift-with-wrap or any "each cell from its neighbours" rule computes the whole next vector from the old vector in one assignment. Boundary cells use the wrapped or clamped neighbour the prompt states, not a copy of the interior formula.
- → If any cell reads a value already updated on the same edge, **Rule 7 FAIL**.

### Rule 8 — Widths, masks and seeds come from the prompt

- Mask explicitly, size the counter so the terminal value fits, and never assume a period that was not derived from the polynomial.
- → If the mask or seed is invented, **Rule 8 FAIL**.

### Rule 9 — A toroidal grid is modulo arithmetic, never border special-casing

- A "16x16 toroid" means every neighbour index is taken modulo 16, so the corner cell has eight
  neighbours like any other. With a power-of-two size the modulo is a mask:
  `r_up = (r + 1) & 15`, `r_dn = (r - 1) & 15`, likewise for the column, and the neighbour index is
  `r_up * 16 + c_left`.
- Sum the eight neighbours by computing eight masked indices; do **not** add border branches - a
  special case for the edges changes every wrapped row and column at once.
- The same masking rule applies to any "wrap around" counter, ring buffer or shift index whose
  length is a power of two.
- → If the wrap is implemented with `if` branches on the border, **Rule 9 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** Counter and recurrence prompts matched 18 of 145. Boundary off-by-one, a BCD chain that tests only the neighbour, and a tap XORed into the wrong bit account for the failures; the history-buffer direction rule is not part of this skill: its trigger is a shifting register, not a counter.

| Case | Observation | Outcome |
| --- | --- | ---: |
| Terminal value counted one edge late | output one cycle off | L1 |
| BCD digit advances before the lower digit wraps | `0099` -> `0110` | L1 |
| Tap XORed into the slot that shifted out | first step already differs | L1 |

## Repair Procedure

1. Rewrite the contract numbers and both candidate sequences for the failing boundary.
2. Compare the failing cycle with the two candidates and pick the one the sentence supports.
3. Fix only the terminal comparison, the carry expression or the bit mapping.
4. Before returning, walk the boundary twice: the edge that reaches the terminal value and the edge after it.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not saturate unless the larger count is unobservable.
- Do not change the count direction to match a fixture.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
