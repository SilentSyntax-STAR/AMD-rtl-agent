---
name: rtl-serial-and-shift-semantics
description: Serial and shifting registers: bit order and direction, entry and fill bit, read-out end, history direction, and the carry or phase a bit-serial datapath must hold.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Serial and Shift Semantics

## Skill Metadata
- **Name:** `rtl_serial_and_shift_semantics`
- **Description:** Serial and shifting registers: bit order and direction, entry and fill bit, read-out end, history direction, and the carry or phase a bit-serial datapath must hold.
- **Trigger:** A register whose contents move one position per edge, a serial stream assembled into a word, or a word arriving one bit per clock with a value carried between bits.
- **Keywords:** `shift register`, `shift_ena`, `shifted`, `shift`, `msb`, `lsb`, `most-significant`, `least-significant`, `rotate`, `rotates`, `rotator`, `rotation`, `serial`, `bit-serial`, `two's complement`, `2's complement`, `carry`, `crc`, `checksum`, `history`, `delay line`
- **Route weight:** 18
- **Reference:** `shift_direction.md`

## System Prompt

Decide the direction and the entry bit from a quoted sentence, write the expression for both readings, and trace one bit for two edges before you emit the module. A named entry bit (`S feeds Q[0]`) beats the order word, and `{new, q[W-2:0]}` is the reversal of `{q[W-2:0], new}`. For bit-serial arithmetic the state is what must be carried between bits: a carry, a phase, or a running value - never a one-bit function of the current bit.

## Rules

### Rule 1 — Bit order and direction, chosen by the sentence

- `MSB first` = the first bit received becomes the most significant bit of the assembled word (`q <= {q[W-2:0], in}`); `LSB first` = the first bit received becomes the least significant bit (`q <= {in, q[W-1:1]}`). `shifts right` moves every surviving bit to a lower index, `shifts left` to a higher one.
- For a bit-serial datapath, LSB first is also the natural order for a carry chain: the first bit is the least significant, so the carry propagates in the direction the clock runs.
- **A rotate is a shift whose fill bit is the bit that fell off**, and the direction word still decides the concatenation: `rotates right` moves every bit one place **toward the LSB**, so `q <= {q[0], q[W-1:1]};` (the LSB wraps to the MSB), while `rotates left` moves them **toward the MSB**, `q <= {q[W-2:0], q[W-1]};` (the MSB wraps to the LSB).
- Take the enable/selection code from the sentence (`2'b01 rotates right` means exactly that), never from which code "looks like" left. Check with one bit: put a single `1` in the register, enable one edge, see where it landed.
- Write both candidate expressions and pick one by the quoted sentence, never by "what a shift register usually does". Recipes: `reference/shift_direction.md`.
- Self-check before submitting, with one bit: drive the first received bit as 1 and every following
  bit as 0, then read the assembled word. It must come back with a single 1 at the index the
  protocol assigns to the *first* received bit (bit 0 for LSB first, the top bit for MSB first). If
  the 1 comes back at the far end, the write used the other concatenation; if the whole assembled
  word is the bit-reversal of what was sent, it is the same defect.
- → If the write expression contradicts the quoted order/direction word, **Rule 1 FAIL**.

### Rule 2 — Name the entry bit

- When the prompt names the bit that receives the new value (`S feeds the input of Q[0]`, `the new bit goes into bit 0`), that sentence decides the direction: write it bit by bit (`q[0] <= S; q[W-1:1] <= q[W-2:0];`) and check that after one enabled edge with `S=1` on a zero register exactly `Q[0]` is 1.
- `MSB is shifted in first` describes where the first bit ends up after `W` shifts; it does not move the entry point.
- → If the named entry bit and the write expression disagree, **Rule 2 FAIL**.

### Rule 3 — Pick the concatenation from the entry bit, not from the "MSB first" phrase

- There are exactly two write expressions for a shift register of width `W`:

  | new bit enters | expression | data moves |
  | --- | --- | --- |
  | bit 0 (the low end) | `q <= {q[W-2:0], in};` | toward higher indices |
  | bit `W-1` (the high end) | `q <= {in, q[W-1:1]};` | toward lower indices |

  Write the chosen one on a comment line together with the sentence that decided it, then use it everywhere.
- **"`S` feeds the input of `Q[0]`", "the new bit goes into bit 0", "the input enters at the LSB" name the entry
  bit**: they force the first expression. "`S` drives `Q[7]`", "the new bit enters the MSB", "shifts into the top
  bit" force the second.
- **"MSB is shifted in first" is not an entry point.** It says where the *first received* bit ends up after `W`
  shifts (at the top), which is exactly what the first expression produces. Reading it as "put the incoming bit
  at the MSB" inverts the register: `q <= {in, q[W-1:1]}` sends every bit the wrong way, and the design is then
  bit-reversed rather than merely off by one.
- **"shifts left" / "shifts right" describe the movement, not the entry**: left means toward higher indices
  (same as the first row), right toward lower (second row). If the prompt gives both an entry bit and a
  direction, they must agree; when they seem to disagree, the explicit entry bit wins and the comment records why.
- The two expressions are the only candidates - do not invent a third. Verify with the one-bit test of Rule 1
  before submitting.
- → If the write expression moves the data away from the stated entry bit, **Rule 3 FAIL**.

### Rule 4 — Fill bit explicitly

- Zero, the sign bit for an arithmetic shift, the outgoing bit for a rotation, or the parallel input when loading; every destination bit must be assigned on every path.
- → If a bit is left unassigned on some path, **Rule 4 FAIL**.

### Rule 5 — Priority when the register is shared

- When the same register is also loaded or counted, take the priority from the quoted sentences and make the enables mutually exclusive. If the prompt says the controls never occur together, any behaviour there is acceptable but every other path must stay correct.
- → If two enables are wired as if they could be active together, **Rule 5 FAIL**.

### Rule 6 — A multi-bit shift is one assignment

- Write the whole vector assignment, not a bit-by-bit loop whose result depends on evaluation order.
- → If the result depends on statement order, **Rule 6 FAIL**.

### Rule 7 — Read the output from the declared end

- The **entry end** receives new bits, the **far end** holds the bit that arrived `N` cycles ago. A delay line's output is normally the far end; a pass-through of the newest bit is the usual wrong answer.
- Decide from the sentence or from the timing row the prompt gives, and write the choice in a comment.
- → If the output taps the wrong end, **Rule 7 FAIL**.

### Rule 8 — History buffers: which end enters and which leaves

- `{old, bit}` puts the new bit at the LSB and moves old bits toward the MSB; `{bit, old[W-1:1]}` is the mirror. A misprediction that loads a whole word loads it as given, not shifted.
- A branch/outcome history register shifts the **newest** outcome into the LSB and keeps the older bits: `history <= {history[W-2:0], taken};`. Writing `{taken, history[W-1:1]}` runs the history backwards, and the index derived from it then selects the wrong entry.
- → If the shift direction or the load form differs from the prompt, **Rule 8 FAIL**.

### Rule 9 — Trace one bit before and after coding

- Before coding: state in words which way the index moves. After coding: take `b0 = 1` followed by zeros and write the register contents after two edges; if the first bit is not where the sentence says it must land, the expression is the mirror of the right one.
- → If the two-edge trace disagrees with the sentence, **Rule 9 FAIL**.

### Rule 10 — The carried item is the register

- Carry into the next bit, phase flag or running value; the visible output is a function of it and possibly the current bit.
- → If the design has no register for the carried value, **Rule 10 FAIL**.

### Rule 11 — Two's complement keeps the leading-zero prefix, then inverts

- LSB first, the output is: `0` for every bit before the first `1`, `1` for the first `1` itself, and `~x` for every bit after it. Read that as three phases, not as a one-bit formula:

  | position of the current bit | output |
  | --- | --- |
  | before the first 1 (leading zeros) | `0` |
  | the first 1 | `1` |
  | after the first 1 | `~x` |

- The inversion region is entered by the first `1` and **never left** (until reset). Inside it the mapping is strictly `x=0 -> 1`, `x=1 -> 0`: a `1` after the first `1` must produce **0**, not 1. A design that keeps the output at 1 for `x=1` in the inverted region has the region backwards - this is the most common defect of the class.
- Encode the phase in the state: `still-zero` -> `inverted`. If the spec asks for a Moore machine, fold the output value into the state as well, so the output decode reads only `state`; never read `x` in the output expression of a Moore spec.
- Self-check before writing the assignment block, with two abstract words: one that has leading zeros before its first `1`, and the all-zero word. Walk both through your phase table; if a row differs, fix the table, not the output expression.
- → If the output ignores the first-1 prefix, keeps a 1 in the inverted region, or the output expression reads the input in a Moore spec, **Rule 11 FAIL**.

### Rule 12 — Reset value of the carried register

- For `+1` the carry starts asserted; for a CRC usually zero; an all-zero word must still produce the stated output.
- → If the reset value contradicts the arithmetic, **Rule 12 FAIL**.

### Rule 13 — `done` is a one-cycle pulse in the state after the last sample

- `done` (or `out_valid`) is asserted in **one** state and for **one** cycle: the state entered after
  the last bit was sampled. Asserting it in the last data state is one cycle early; holding it in the
  next state is one cycle long - both look plausible and both fail the whole frame.
- With a start/stop frame the ordering is: sample stop bit in state `Rx`, move to `Done` on the next
  edge, `done = 1` in `Done`, leave to `Idle`.
- → If `done` shares a state with the last data sample, or is asserted for more than one cycle,
  **Rule 13 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** Shift and bit-serial prompts match 20 of 145. The serial two's-complement task fails in every full run; the recurring error is treating `~x + 1` as a one-bit function of the current bit instead of a phase machine. The history-buffer direction rule belongs here: its trigger is a shifting register.

| Case | Observation | Outcome |
| --- | --- | ---: |
| Direction reversed relative to the order word | assembled word mirrored | L1 |
| Two's complement implemented as a one-bit function | leading zeros inverted | L1 |
| Registered output used as a Mealy output | output depends on the current bit | L1 |
| All-zero word not handled | output = 1 after reset | L1 |
| History shift written backwards | index selects the wrong entry | L1 |

## Repair Procedure

1. Quote the order/direction sentence and write the two candidate expressions.
2. Trace `b0 = 1` through two edges for each candidate and keep the one that matches the sentence.
3. For bit-serial arithmetic, write the phase table (input bit, phase, output bit, next phase) and check the all-zero word and a word ending in zeros.
4. Change only the direction, the entry bit, the read-out end or one phase transition - one failure class per edit.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not reverse a direction to make one example row match; the sentence wins.
- Do not add a reset to a pure delay line unless the prompt asks for one.
- Do not collapse the phase into a single carry bit.
- Do not assume the word starts with a 1.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
