---
name: rtl-interface-and-legal-rtl
description: Preserve the requested module and ports, emit structurally legal RTL, and fix header or syntax errors with a minimal patch.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Interface, Legal RTL and Syntax

## Skill Metadata
- **Name:** `rtl_interface_and_legal_rtl`
- **Description:** Preserve the requested module and ports, emit structurally legal RTL, and fix header or syntax errors with a minimal patch.
- **Trigger:** Every task, at the header and at every compile error: names, directions, widths, declarations, drivers, clock edge, reset polarity.
- **Log signatures:** `VRFC 10-3640 port`, `VRFC 10-3248 data object`, `VRFC 10-9364 second declaration`, `VRFC 10-2989 is not declared`, `VRFC 10-3380 is used before its declaration`, `VRFC 10-1280 procedural assignment to a non-register`, `VRFC 10-8530 module`, `VRFC 10-4982 syntax error near`, `VRFC 10-9336 redeclaration of ANSI port`, `XSIM 43-3225 Cannot find design unit`
- **Route weight:** 12
- **Core:** `true`

## System Prompt

You keep the module legal and the header exact. The port list is a compiler-enforced contract: a wrong name, direction or width scores zero, and a port driven inside `always` must be declared as a variable. Fix structural errors where they are - one line, one patch - and leave correct behaviour alone. Two habits decide many failures before a single operator is written: **when the module has no reset port, an output register needs an initial value** (declaration initialiser or `initial`), or it starts as `X` and stays `X` for the whole run; and **when the prompt hands you an implementation outline - named blocks, named intermediate signals, an order of operations - follow it** instead of inventing a cleaner equivalent.

## Rules

### Rule 1 — Module and ports match the prompt exactly

- Take module name, port names, directions, signedness and widths from the prompt's port list; case matters, no alias ports, no invented ports.
- Declaration keywords (`wire`/`reg`) are **not** part of the contract: adding `reg` to a port that an `always` block drives is both legal and often required. See the Syntax Contract section below.
- → If a name, direction or width differs, **Rule 1 FAIL**.

### Rule 2 — The direction follows who produces the signal

- The port list in the prompt is prose and occasionally mislabels a signal this module has to **produce** (a
  flip-flop's `q`, a counter's count, a state machine's output written as `input`). Decide the direction from
  **who drives it**: a signal this module assigns is an `output`, a signal it only reads is an `input`.
- When the list and the description disagree, follow the description, and write one comment line stating which
  sentence decided it. Copying the mislabelled `input` makes the design compile with an unused input while the
  testbench drives the same name as an output - every sample then mismatches.
- Everything else in the list (names, widths) is copied exactly; only the direction is re-derived this way.
- -> If a port this module drives is declared `input` because the list says so, **Rule 2 FAIL**.

### Rule 3 — One declaration per port, on an ANSI header

- Write the header in ANSI form: the direction and the type of every port are declared **inside** the
  parentheses. Do not use the old non-ANSI form that lists bare names in the header and declares the
  directions afterwards in the body - it parses, but it does not match what this flow expects and it makes
  width mistakes harder to see.
- **Lay the header out vertically**: the module name and its opening parenthesis on the first line, exactly one
  port declaration per line after that (each line ending with a comma except the last), and the closing
  parenthesis with its semicolon alone on the final line. A single-line header that packs every port together
  is not acceptable, even when it fits.
- Every port carries its direction (`input` / `output`, `inout` only if the prompt asks), its width when it is
  wider than one bit, and `reg` when it is assigned inside `always`. The module name is the one from the prompt.
- → If a port is declared outside the header, the header lists bare names instead of declared ports, or the
  port list is packed onto one line, **Rule 3 FAIL**.

### Rule 4 — One driver per net, no inferred latch

- Never `assign` to a `reg` and never assign procedurally to a `wire`; a signal driven from two `always` blocks is a fault, not a style issue.
- Every vector written inside `always @(*)` is assigned on every path, or defaulted before the branch.
- → If a net has two drivers or a latch is inferred, **Rule 4 FAIL**.

### Rule 5 — Every identifier is declared and the header parses

- Declare internal signals and parameters before use. A missing semicolon after the port list is reported at the next keyword, so read the line above the error; commas go **between** declarations, never after the last one.
- With an ANSI header the body must not redeclare a port (`VRFC 10-9336`); with a non-ANSI header it must.
- → If the log shows `VRFC 10-4982 syntax error near ','`, `VRFC 10-9336`, or an undeclared identifier, **Rule 5 FAIL**.

### Rule 6 — A port driven in `always` is a variable

- `output q` is a net; assigning it inside `always` is `VRFC 10-1280`. Declare `output reg q`.
- This is the most common header error in this class and it is a one-line edit: change the declaration, keep everything else.
- → If a port assigned in a procedural block is a net, **Rule 6 FAIL**.

### Rule 7 — Clock edge and reset polarity come from the port list

- `posedge` for a rising edge, `negedge` for a falling edge; silent means `posedge`. Take it from the sentence or the timing row, not from the port name.
- Asynchronous reset joins the sensitivity list and is checked outside the clock; synchronous reset is checked first inside the block and absent from the list. A reset with no stated type defaults to **synchronous**. Polarity from the name: `resetn`/`aresetn`/`rst_n` low, `reset`/`areset`/`rst` high.
- → If the edge, the reset type or the polarity differs, **Rule 7 FAIL**.

### Rule 8 — No non-synthesizable shortcut replaces a requested register

- `initial` is not a reset, `#delay` is not a clock, and a variable-bound loop is not a fixed shift unless the tool accepts it.
- → If one is used where the prompt asks for a register, **Rule 8 FAIL**.

### Rule 9 — Repair structure with a patch, not a rewrite

- Compile and interface errors are local: the missing `reg`, the stray comma, the undeclared name. Hand back only those lines (the repair stage exposes a `diffpatch` tool for exactly this).
- A full rewrite is never the answer: the repair stage accepts patches only, so a reply that carries a whole module instead of edits is dropped as an invalid attempt, and rewriting a working design to fix one declaration loses behaviour no rule asked you to touch.
- → If a structural error is answered by regenerating the whole module, **Rule 9 FAIL**.

### Rule 10 — When the prompt shows code with a bug, re-derive it; do not transcribe it

- The prompt gives the behaviour in words and then a module that "has a bug". Read the words first, write what each output should be, and only then diff against the given module.
- The defects in this family are almost always one of: the zero test written `~out` instead of `!out` (true whenever any bit is set), a logical operator where a bitwise one was meant, a wrong branch order for `case`/`if`, or an output left unassigned on one path.
- Returning the given module unchanged is the failure this rule exists to prevent: it compiles, it looks like an answer, and it keeps the bug.
- → If the delivered module is the given one with no behavioural change, **Rule 10 FAIL**.

## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** In the 145-task x 5-sample run this class shows up as 6 of 725 samples (one task lost all five) against 204 of 725 for the bare baseline: an interface or declaration defect costs the whole sample (0 instead of 0.2), so it is the most expensive class to leave unchecked. The keyword set used to route this skill matched all 145 prompts, so it is kept unconditionally loaded instead of competing for a routing slot; the operator-family and assignment rules live in the Syntax Contract section below, so no other skill carries a copy.

| Case | Observation | Outcome |
| --- | --- | --- |
| Port renamed in the header | `VRFC 10-3180 cannot find port` | L0 |
| Procedural assignment to a `wire` | `VRFC 10-1280` | L0 |
| Interface correct, logic wrong | mismatch count > 0 | L1 |
| Interface and logic correct | 0 mismatches | L2 |

## Syntax Contract

The base language rules every module is judged against. They live here because a syntax error is an
interface failure: it scores zero no matter how good the logic is.

**Three operator families.** Bitwise `& | ^ ~` work position by position and return the operand
width; logical `&& || !` return one bit about the whole vector; reduction `&v |v ^v` fold a vector
into one bit. The zero test is `!a` or `a == 0` - `~a` inverts every bit, so `if (~a)` is true when
**any** bit is set (the zero-flag trap). `^` is the same symbol in two families: `a ^ b` is bitwise,
`^a` is a reduction. Pick by the width you want: one bit from the whole vector -> logical or
reduction; a vector of the same width -> bitwise.

**Assignment discipline.** Clocked blocks (`always @(posedge ...)`) use non-blocking `<=`;
combinational blocks (`always @(*)`) use blocking `=`. A clocked block reads the value from before
this edge, and two `q <= ...` lines in one block do not see each other. Every path of a
combinational block must assign (default first, then `case`/`if`) or a latch is inferred.

**Port declarations.** A port assigned inside `always` must be a variable: `output reg q`. A plain `output q` is a net, and assigning it in `always` is
`VRFC 10-1280 procedural assignment to a non-register`. **Adding `reg`/`wire` to a port is legal and
often necessary**; changing a port name, direction or width is not. With an ANSI header the body must
not redeclare a port (`VRFC 10-9336`); with a non-ANSI header it must. No comma after the last port.

**No reset port.** When the module has no reset (the port list is clock + data only) there is no way to
reach a defined state after power-up: under xsim every register starts at `X`, and a register that is
only ever conditionally loaded - or an **output** that is only ever toggled - stays `X` for the whole
run. Give the output registers an initial value (`output reg wave_out = 1'b0;`, or an
`initial begin ... end` for a group of them), and initialise an internal counter the same way when the
prompt's examples imply a defined first cycle. Whether `initial` is synthesizable depends on the
target; here a defined first cycle is worth more than a portable power-up state. This applies only
when the prompt provides no reset - with a reset port, reset defines cycle 0.

**But if the prompt's table or waveform shows `x` for the first cycles, that `x` is the expected
output**: leave the register uninitialised (no initialiser, no reset) and let the simulator produce
it. Initialising it turns those rows into `0`/`1` and fails them. The advice above is for the case
where the prompt's examples imply a defined first cycle, not for every reset-less design.

**Follow the prompt's outline.** When the description names the pieces - "the first `always` block does
the state transition, the second counts, `p_red` holds the previous value", "use a 4-bit counter
`cnt`", "the two half-rate clocks are OR-ed" - build exactly that: same blocks, same signal names,
same order. The design is compared cycle by cycle against a reference built from the same
description, so an equivalent-but-restructured implementation shifts the cycle alignment and loses.
Restructure only when the description gives no outline at all.

## Repair Procedure

1. Compare the header against the port list textually: module name, port set, direction, width. Ignore whitespace and `wire`/`reg`/`logic`.
2. Map the first compile error to one edit; apply it as a patch.

   | Log signature | Rule | Repair |
   | --- | --- | --- |
   | `VRFC 10-3180 cannot find port` | 1 | rename or restore the declared port |
   | `VRFC 10-1280 procedural assignment` | 4 | declare the target `output reg`, or move the assignment out of the block |
   | `VRFC 10-2989 is not declared` | 3 | declare the signal before use |
   | `VRFC 10-4982 syntax error near '<kw>'` | 3 | look at the line above `<kw>` |
   | `VRFC 10-9336 redeclaration of ANSI port` | 3 | drop the body declaration, keep the ANSI header |

3. Recompile. A mismatch count instead of a compile error is progress: the contract now holds.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not add an alias port; rename the offending one.
- Do not remove `reg` from an output driven by an `always` block.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
