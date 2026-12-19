---
name: rtl-protocol-and-window-semantics
description: Sequence detectors and window protocols: overlapping, contiguous or gapped matches, fixed windows, serial framing and handshakes - who consumes each sample and when completion is published.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Protocol and Window Semantics

## Skill Metadata
- **Name:** `rtl_protocol_and_window_semantics`
- **Description:** Sequence detectors and window protocols: overlapping, contiguous or gapped matches, fixed windows, serial framing and handshakes - who consumes each sample and when completion is published.
- **Trigger:** A sequence detector or a repeated window over a serial stream: start/stop/ack semantics, fixed windows, "checks the next N cycles", "and so on", or an overlap question.
- **Keywords:** `sequence`, `sequence detector`, `pattern`, `bit stream`, `sticky`, `overlap`, `window`, `frame`, `start bit`, `stop bit`, `handshake`, `acknowledge`, `ack`, `valid`, `ready`, `stall`, `back-to-back`, `timeout`, `watchdog`, `serial`, `clock cycles`, `next three`, `consecutive`, `detector`
- **Route weight:** 18
- **Reference:** `window_k_of_n_skeleton.md`

## System Prompt

You draw the transaction as edges before writing the state machine: what consumes the trigger, what consumes the payload, what publishes completion. Framing and window errors are invisible until the boundary, so the boundary is where you look. Two invariants run through this skill: once a window is open every clock edge consumes exactly one sample, and `done` is a decode of a dedicated completion state entered only on success.

## Rules

### Rule 1 — Name the three edges of every transaction

- The sample that starts it, the samples it consumes, the sample that publishes completion. If the prompt is silent, derive it from an example.
- → If any of the three is unspecified, **Rule 1 FAIL**.

### Rule 2 — Overlap: every state means "the longest prefix that is still a suffix"

- A pattern matcher's state does **not** mean "how many bits I have accepted in this attempt"; it means **the length
  of the longest prefix of the pattern that is a suffix of everything received so far**. Those two differ exactly
  when the pattern can overlap itself, and that difference is where detectors lose matches.
- **Fill a fallback table before writing any case statement.** For every progress `k` (0 … `len(p)-1`) and every
  incoming bit `b`, the next progress is the largest `j` such that `p[0 .. j-1]` equals the last `j` bits of
  `p[0 .. k-1]` followed by `b`; `j = k + 1` when the bit simply continues the prefix, and `j` may also be a value
  **larger than one** when the tail of an abandoned attempt already spells a shorter prefix. Compute it by trying
  `j` from `k + 1` downwards and taking the first that matches - never by "go back to the start" and never by
  "go back one state" unless that is what the table says.
- Write that table into the code as a comment (one line per `(k, b)`), then let every arm of the case statement
  come from it. Two rows that look alike in the pattern usually have different fallbacks.
- **A sticky detector latches high after the match and stays high until reset.** The prompt says the output
  "remains 1 until reset" (or shows one pulse then a level): that is a separate decision from the fallback table,
  and a detector that resets its own progress while holding the output high is still wrong.
- Symptom of a collapsed fallback: the design matches the first occurrence and then misses those that start
  inside it, so the mismatch count rises with how often the pattern overlaps itself, and the first wrong cycle
  is always the one right after a partial match.
- -> If a partial mismatch returns to a state shorter than the fallback table says, **Rule 2 FAIL**.

### Rule 3 — A state may skip sampling only when the prompt says so; write the cycle numbers down

- Before the state machine, write **the three cycle numbers of one window** on a comment line: the cycle that
  takes sample 1, the cycle that takes sample `N`, and the cycle that publishes the result. Take them from the
  prompt's own sentence ("examines `w` in the next three clock cycles", "sets `z` in the following clock
  cycle", "continues checking for the next three cycles"), not from a rule of thumb.
- A state whose outgoing transition does **not** read the window input is allowed only in one of three cases,
  and the comment must say which one it is:
  1. **Fixed-count wait** - the prompt fixes how many cycles the state lasts, so the successor is unique by
     construction (a payload shift `B0 -> B1 -> ... -> B7`, a fixed idle count).
  2. **Hold / terminal** - the state is the end of the transaction and holds until a new start condition
     (`Done -> Done`, `DEAD -> DEAD`).
  3. **The prompt's explicit result cycle** - "the result appears in the following clock cycle" names one cycle
     that publishes and does not sample, after which the next window starts.
  4. **A duration the prompt fixes** - "set `f` to 1 for one clock cycle", "hold `g` until reset", "within at most
     two clock cycles", "wait one cycle": the number of cycles is dictated by the sentence, so those states move
     on unconditionally (`A: next = B;`, `P0: next = P0;`). This is a *required* shape, not a hole - the check
     that rejects unconditional transitions must not fire here, and when it does the state table is fine and
     the FSM should keep it.
- Anything else that skips sampling is a hole: it swallows one sample per window, the first window still passes
  and every later one is shifted. If the same verdict cycle also starts the next window (the sentence says the
  machine continues "and so on" right away), the publish state's transition **does** read the input - decide
  this from the sentence, and note the decision.
- **Two independent checks** on your own table: (a) the number of samples taken between two consecutive window
  starts equals `N`; (b) every skipping state belongs to one of the three cases above and is named in the
  comment. A table with one skipping state that has no such justification is off by one sample.
- -> If a state skips the input without being one of the three cases, or the cycle numbers were never written
  down, **Rule 3 FAIL**.

### Rule 4 — Count the window per state arithmetically

- Name each window state by the number of ones it carries (`B1_1` = one one so far) and for every state write both arms as `k_after = k + w` and `z = (k_after == k_wanted)`.
- A state carrying **0** ones with `w = 1` ends at 1, so it can never match: for `exactly 2 of 3` the arm is `B2_0: next = R0;` for both values of `w`. Writing `B2_0: next = w ? R1 : R0;` turns a 1-one window into a "match" and is the classic slip in this family.
- → If a state's two arms do not follow from `k_after = k + w`, **Rule 4 FAIL**.

### Rule 5 — Framing: start, payload, stop, error, recovery

- Latch the payload on the completion edge; a failed stop must not become a success from a later idle bit.
- **`done` is a decode of the state, not a register.** Declare the port as `output done` (**not**
  `output reg done`) and write `assign done = (state == DONE);`. The `reg` keyword is the tell: it means the
  signal will be assigned in a clocked block, and `done <= (state == DONE);` makes it appear **one cycle after**
  the machine entered `DONE`. Every frame is then acknowledged late, and the reference - which decodes the same
  state combinationally - disagrees on exactly one sample per frame.
- **The payload shift direction follows the protocol's bit order. Trace it once, do not reason about it.**
  Take eight data bits `b0 b1 ... b7` in arrival order and a register `byte_r` of width `W`; shift once per bit
  and look where `b0` ends up:

  | protocol | expression to use | after the eighth shift | verdict |
  | --- | --- | --- | --- |
  | **LSB first** ("least significant bit first"): `b0` is bit 0 of the word | `byte_r <= {in, byte_r[W-1:1]};` | `byte_r[0] = b0` (b0 at the low end) | **correct** |
  | LSB first, but written as | `byte_r <= {byte_r[W-2:0], in};` | `byte_r[W-1] = b0` (b0 at the top) | **bit-reversed** |
  | **MSB first**: `b0` is the top bit of the word | `byte_r <= {byte_r[W-2:0], in};` | `byte_r[W-1] = b0` | **correct** |
  | MSB first, but written as | `byte_r <= {in, byte_r[W-1:1]};` | `byte_r[0] = b0` | **bit-reversed** |

  Both expressions compile, both keep the frame timing, and the wrong one only reverses the byte value: the
  symptom is a design whose `done` is on time while a fraction of the samples mismatch on the data output.
  So do the trace above (or send a single `1` as `b0` and see which end it lands on) before submitting; the
  left/right wording in the prompt is about the *data value*, not about the direction of the `<=`.
- **A bad frame owns its own state.** On a wrong stop bit the machine goes `STOP -> ERR`, and `ERR` holds while
  the line is not idle and returns to `START` only when the line is high again. It must **not** go to `DONE`:
  `DONE` publishes `done`, so routing the error path there reports every broken frame as a success, and the next
  frame then starts from the wrong place. `STOP -> DONE` is legal only on a correct stop bit.
- **Back-to-back frames leave no idle cycle: `DONE` branches on the input.** After a correct stop bit the line
  may already be low, which means the next start bit has begun on that very cycle. So the completion state must
  read the input and go **straight to the first payload state** in that case, and only fall back to `IDLE` when
  the line is still high. Writing `DONE: state <= IDLE;` unconditionally throws away the start bit of every
  back-to-back frame - the same defect as a window that spends a cycle publishing without sampling: the first
  frame is right, every following one is shifted, and the mismatch list starts clean and then goes wrong.
- **Every state that can be followed immediately by new data must read the input.** If the prompt says the
  receiver keeps looking, or the line can start again at once, no state may leave on a constant next state
  except a hold/terminal state (a state that waits for the line to go idle is exactly such a state and must
  test the line).
- **Branch on the start condition, not on a generic "is the line idle".** Fix the polarity first: a start bit is
  the level that is *not* idle - with an idle line of `1` the start bit is `0`, with an idle line of `0` it is
  `1`. On the completion cycle sample that same level and choose between the two destinations:
  `done_state: next = start_seen ? first_payload_state : idle_state;` - into the payload when the next start
  bit is already present, into idle when the line is still idle. Getting the polarity backwards sends an idle
  line into the payload and a real start bit into idle, which is the same one-sample shift as not branching at
  all, and it fails the very first frame.
- Note that the machine may also have a separate `START` state whose only job is to wait for the start level; if
  it exists, the completion cycle can jump into it directly (`done_state: next = START;` when the condition
  already holds) or into the first payload state when the start bit was consumed on that same cycle - the
  choice is fixed by the prompt's sentence, and it must be written down.
- → If the payload changes after completion, a bad frame reaches `DONE`, or `done` is registered rather than
  decoded, **Rule 5 FAIL**.

### Rule 6 — Completion is published one cycle after the last payload sample

- `done` is a decode of a dedicated completion state (`assign done = (state == DONE);`). Never `done = (state == STOP) && in` (fires with the stop bit) and never `done <= (next == DONE)` (fires one cycle early).
- The state that samples the stop bit (or the last data bit) transitions into that distinct state; `done` is never decoded from the sampling state.
- → If completion is published in the sampling cycle, **Rule 6 FAIL**.

### Rule 7 — Handshake holds until acknowledged

- Assert completion and hold it until the acknowledgement; a stalled ack must not lose the completion; back-to-back only when stated.
- → If completion is dropped before ack, **Rule 7 FAIL**.

### Rule 8 — A bounded monitoring window is a counter; adjacent versus separated rounds is part of the contract

- `within at most N cycles` / `in the following N cycles` / `for the next N cycles` is a window with a fixed **end**: keep a small counter (in the state encoding or an explicit register) and decide on the N-th edge. Do not decide on the first edge that already looks conclusive, and do not extend the window because a later sample would have helped.
- `within at most N cycles` counts **the cycle the condition starts**: the first look is on that very cycle, the last on the `N-1`-th after it - N chances, not N+1.
- Decide from the sentence whether consecutive rounds are **adjacent** (`and so on`, `continuously`, `back-to-back`) or **separated**; a separated contract is a state whose edge does not start the next round. Getting this backwards costs one sample per round and only shows at the boundary.
- A "permanent" outcome (`stays 1 until reset`) is a **state**, not a latch.
- → If the window ends early, is extended, or the rounds are chained when the prompt separates them, **Rule 8 FAIL**.

### Rule 9 — Priority is the prompt's ordered chain

- Several inputs high in one cycle: write the arms in the prompt's stated order (`if (!a) ... else if (b) ...`). Two independent `if`s are not a priority chain.
- Only the granted conditions get an arm: a phase that ignores an input has no arm for it, and a condition that only matters on one side (a bump matching the walking direction) never becomes a merged OR.
- A duration counter counts the cycles spent in the phase (entry cycle included), saturates, and is compared as the prompt states - a staying-only counter reads one less, so "more than 20" is `>= 20`.
- A completion state that returns to idle unconditionally loses the next message: reuse the idle state's arms (`DONE: next = in3 ? BYTE2 : IDLE;`).
- → If an arm exists for a non-granted condition, the chain order differs from the stated ranking, or a completion state drops a back-to-back sample, **Rule 9 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** Framing and window errors dominate the serial and streaming tasks across rounds: the detector publishes one sample early, the ack handshake drops a completion, or the window consumes the trigger sample. The window machine, the adjacent-round contract and the ordered priority chain are consolidated here, together with `window_k_of_n_skeleton.md`.

| Case | Observation | Outcome |
| --- | --- | ---: |
| Detector publishes one sample early | output at window end instead of the next cycle | L1 |
| Ack handshake drops a completion | second transaction lost | L1 |
| Trigger sample counted twice | window off by one | L1 |
| Third `1` restarts instead of extending `11` | overlapping match lost | L1 |

## Repair Procedure

1. Write the transaction as a timeline: which edge does what.
2. Mark the first sample whose expected value disagrees and find which edge it belongs to.
3. Move a single assignment or a single transition; never rewrite the framing path in one edit.
4. Before returning, walk the first transaction cycle by cycle (trigger -> payload -> completion) and the first sample of the next one; both must line up with the rule you wrote.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not assume overlap unless the prompt says so.
- Do not re-trigger during an unfinished handshake.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
