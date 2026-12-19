---
name: rtl-pipeline-and-multicycle-semantics
description: Pipeline depth, latency contracts, valid/data alignment, and start/busy/done multi-cycle operations.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Pipeline and Multi-Cycle Semantics

## Skill Metadata
- **Name:** `rtl_pipeline_and_multicycle_semantics`
- **Description:** Pipeline depth, latency contracts, valid/data alignment, and start/busy/done multi-cycle operations.
- **Trigger:** A design that takes more than one cycle on purpose: a pipelined arithmetic unit, a staged multiplier/divider/adder, a `start`/`done` operation, or a throughput/latency sentence.
- **Keywords:** `pipeline`, `pipelined`, `latency`, `stage`, `stages`, `throughput`, `multi-cycle`, `multicycle`, `valid_in`, `valid_out`, `i_en`, `o_en`, `handshake`
- **Route weight:** 16

## System Prompt

These designs are graded on *when* results appear, not only on what they contain. Before writing any RTL, write the latency table: for every output, the number of cycles between the input event and the cycle it becomes valid, and the cycle on which a new operation may start. A pipeline whose arithmetic is right but whose depth is off fails every sample; a multi-cycle unit that ignores `busy` corrupts the operation already in flight.

## Rules

### Rule 1 — Write the latency table before the RTL

- One row per output: `signal | valid from cycle | valid until cycle | source event`. Cycle numbers are relative to the accepted input (`1` = the cycle after acceptance). If the prompt states a latency ("result is available 3 cycles later"), that number is the table; if it shows a waveform or a numbered pipeline ("first stage … second stage …"), count the registers it names.
- → If an output's valid cycle is not written down, **Rule 1 FAIL**.

### Rule 2 — Pipeline depth is part of the contract

- The number of register stages between input and output is fixed by the prompt, not by taste. A 64-bit adder described as N stages must keep N stages even though one combinational `+` would be functionally equivalent: the bench drives one input per cycle and compares each cycle, so a shallower pipeline publishes results N-1 cycles early and every sample after the first mismatches.
- When the prompt names the stages (`a2_ff1`, `stage1`/`stage2`, "first pipeline register"), keep the same count and the same names.
- → If the implemented depth differs from the stated depth, **Rule 2 FAIL**.

### Rule 3 — Valid travels with the data

- Every pipeline stage carries its own `valid` bit (`valid_pipe[i]`), and an output is only meaningful while its stage's valid is high. Delaying data but not valid (or the reverse) is the most common off-by-one in this class.
- A registered output enable (`o_en`) is the input enable delayed by exactly the pipeline depth: `o_en <= valid_pipe[DEPTH-1]`.
- → If an output can be valid at a cycle where its stage's valid is low, or the enable shift is shorter than the data path, **Rule 3 FAIL**.

### Rule 4 — A multi-cycle operation owns the unit until it finishes

- `start`/`busy`/`done`: latch the operands on the accepted `start`, raise `busy` for the whole operation, and ignore (or reject) further `start` pulses while busy. Drop `busy` on the same edge that asserts `done`, so a back-to-back start on the next cycle is accepted.
- Count the cycles with an explicit counter whose terminal value is written down (`cnt == N-1` finishes on the N-th cycle after `start`). Do not end the operation by watching an intermediate value that also appears mid-operation.
- → If a new `start` can overwrite the operands of an operation in flight, or `done` is not a single-cycle pulse, **Rule 4 FAIL**.

### Rule 5 — Self-check with a burst, a gap and a back-to-back start

- Before submitting, walk three scenarios cycle by cycle: two inputs in consecutive cycles, one input after an idle gap, and a second `start` one cycle after `done`. Check that the outputs appear on the table's cycles, that the gap does not shift them, and that the second operation uses its own operands.
- → If any of the three scenarios was not walked, **Rule 5 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks) and `tasks_rtllm` (50 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** Multi-cycle and pipelined designs are where a functionally correct implementation still fails: a 64-bit pipelined adder built as one combinational `+`, a 16-bit multiplier that ignores the `start`/`busy` protocol, a serial-to-parallel converter that publishes on the eighth bit instead of the cycle after. In each case the arithmetic was right and the cycle alignment was wrong.

## Repair Procedure

1. Compare the latency table with the prompt's own numbers; the first row that differs is the defect.
2. Fix depth or the valid chain first, then arithmetic: an arithmetic fix on a misaligned pipeline is invisible.
3. Re-run the burst/gap/back-to-back scenarios.

## Output Format

Return one complete RTL module. Keep the latency table and the scenario walk-through internal; do not append a testbench.

## Behavioral Constraints

- Do not collapse stages to simplify the code; do not add stages to "improve timing".
- Do not rescale the operation to a single cycle because the operator exists in Verilog.
- One operation at a time: never let a second `start` corrupt the operands of the first.
