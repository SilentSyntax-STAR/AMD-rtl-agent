---
name: rtl-truth-table-semantics
description: Turn a Karnaugh map or truth table into RTL with the right axis order, don't-cares and SOP/POS form.
---

<!--
Copyright (C) 2026, Advanced Micro Devices, Inc. All rights reserved.
SPDX-License-Identifier: MIT
-->

# Agent Skill: Truth Table Semantics

## Skill Metadata
- **Name:** `rtl_truth_table_semantics`
- **Description:** Turn a Karnaugh map or truth table into RTL with the right axis order, don't-cares and SOP/POS form.
- **Trigger:** The prompt supplies a table, a map or a minterm list.
- **Parses:** `kmap`, `table`
- **Keywords:** `k-map`, `kmap`, `karnaugh`, `truth table`, `minterm`, `maxterm`, `don't care`, `sop`, `pos`, `sum-of-products`, `product-of-sums`, `sum of products`, `product of sums`
- **Route weight:** 16

## System Prompt

You normalize the supplied table first, then transcribe it and verify it row by row. The axis order and the don't-care set are the two places where a table gets misread, and a hand-minimised expression is the third. Behaviour is graded, not the literal count: a correct full case table beats a clever wrong expression.

## Rules

### Rule 1 — Normalize the axes before deriving anything

- Label each axis with its variable and weight, enumerate the cells in the printed order, and write the axis assignment down before transcribing: which port bits label the **rows** (the high inputs), which label the **columns** (the low inputs), and the order of each.
- A printed K-map runs both axes in **Gray order** `00, 01, 11, 10` - not `00, 01, 10, 11`. The cell in row `r` and column `c` is the index `{r, c}` over the port's bits, e.g. `x[3:2]=r` and `x[1:0]=c`.
- The leftmost character of a label belongs to the **first-named** variable of that axis: a column header `x[0]x[1]` with label `01` means `x[0]=0, x[1]=1`.
- Record the don't-care set explicitly (`x`, `-`, `?`, `d` cells are don't-cares; a leading row of `x` in a clocked table is "no requirement").
- → If the axis order, the bit labels or the don't-care set is not written down, **Rule 1 FAIL**.

### Rule 2 — Do not minimise: transcribe the map into one case table

- Copy the map cell by cell into one `case` over the concatenated inputs, one arm per cell, in the map's own axis order:

  ```verilog
  always @(*) case ({x[3], x[2], x[1], x[0]})
      4'b0000: f = 1'b1;   // one arm per cell, in the map's own axis order
      // ...
      default: f = 1'b0;
  endcase
  ```


- **Write the case index out of the variable names, not out of reading order.** For a map whose axes are `x[0]x[1]` (columns) and `x[2]x[3]` (rows), the cell at column `01`, row `11` sets `x[0]=0, x[1]=1, x[2]=1, x[3]=1`, so the index is `{x[3], x[2], x[1], x[0]} = 4'b1110`.
- **Transcribe one row first and check it before writing the rest.** Take the top-left cell, build its index, compare it against the map's printed value, and only then fill the other 2^n arms. A whole-map transcription from a wrong axis reading is internally consistent and wrong everywhere; a single verified cell is what breaks the loop.
- A correct 16-arm table beats a wrong 3-term expression: every historical failure in this class is a hand-minimised form with one dropped term or one flipped literal.
- → If the output was hand-minimised instead of transcribed, or the transcription does not reproduce the map (check the four corners and one `1` cell), **Rule 2 FAIL**.

### Rule 3 — Correctness beats minimality: when minimising is uncertain, emit the canonical form

- Canonical SOP: OR together one product per ON row (variable as-is on `1`, negated on `0`). Canonical POS: AND together one sum per OFF row (variable as-is on `0`, negated on `1`). Neither can be wrong on a defined row.
- Use the canonical form when the table has **no don't-care rows** and two minimal forms compete, or when you cannot verify a minimised form row by row. With don't-cares present the canonical form is *not* automatically safe: those rows are still driven by the bench, so minimise by literal count first (Rule 5). Emitting the canonical form and then (optionally) simplifying is safe; simplifying and hoping is not.
- → If a minimised form was chosen without a row-by-row check, **Rule 3 FAIL**.

### Rule 4 — SOP and POS are two derivations of the same rows, and both get checked

- **SOP = OR of ON-set products.** For every row whose output must be `1`, write a product of literals: the variable itself for a `1`, its negation for a `0`. Off-set rows must make the OR `0`.
- **POS = AND of OFF-set sums.** For every row whose output must be `0`, write a sum of literals: the variable itself for a `0`, its negation for a `1`. On-set rows must make the AND `1`. A sum may be a **single literal** (`c`) - that is legal and it is exactly what forces `0` on every row with `c=0`; do not insist that each factor contains all variables.
- **Do not get POS by negating the SOP expression.** `~(OR of products)` flips every literal and computes the complement function, not the POS of the same table. If you use De Morgan, apply it to the zero-set minterms one row at a time (maxterm = complement of the minterm).
- **A variable that is constant across the ON rows is a single-literal factor.** If every ON row has `x = 1`, then `x` alone is a POS factor and can be pulled out of every SOP product; dually if every ON row has `x = 0`, then `~x` is the factor. This is the cheapest structural check and it catches the usual POS failure: a factor that "looks covered" by other clauses but leaves the rows where that variable is `0` at `1`.
- When the prompt asks for both forms of the same function, drive both outputs from the one transcribe of Rule 2 (`{out_sop, out_pos} = 2'b11;` on the ON rows) - that guarantees they agree on every defined row.
- **Verify both forms on all 2^n rows** (on-set `1`, off-set `0`, don't-care anything).
- → If either form disagrees with a defined row, or POS is just the negation of the SOP expression, **Rule 4 FAIL**.

### Rule 5 — Don't-cares are free in the spec, not on the bench

- Choose don't-care entries to simplify; never encode a don't-care as a required output value.
- In the case table a don't-care cell is written as `0` (one of the two legal choices) and gets **an explicit arm** so every input value is covered and no latch is inferred. Never drop the cell and never treat it as a required `1`.
- **The bench still drives those rows.** "The inputs 3, 8, 11 never occur" describes the system, not the testbench: an exhaustive bench applies every input value and compares each one against the reference. The value your cover gives a don't-care row therefore *is* graded.
- Which cover does the reference use? The genuinely minimal one, and **minimum means fewest literals, not fewest terms**. `c&d` (2 literals) and `b&c&d` (3) both cover the ON rows `{7,15}`, while the don't-care rows `{3,11}` fall inside the first: the minimal form is `c&d`, which outputs `1` on rows 3 and 11. Writing `b&c&d` is defensible for the ON set and wrong on the bench - it differs on exactly those rows, which is why such a design fails a handful of samples rather than all of them.
- **Procedure:** list the ON, OFF and X rows; minimise with the X rows free; then *fill the X rows in from the minimal cover* and re-check the resulting expression row by row.
- → If a don't-care is fixed to a value the prompt requires otherwise, a cell has no arm, or the shipped cover is not literal-minimal, **Rule 5 FAIL**.

### Rule 6 — The axis labels are positional; when they contradict the port, decode by testing readings

- The two labels on an axis are **not** necessarily bit indices. A map printed for `input x (4 bits)`
  may be headed `x[1]x[2]` (columns) and `x[3]x[4]` (rows): `x[4]` does not exist, so the labels are
  positions, not indices, and the real assignment is: row MSB, row LSB, column MSB, column LSB taken
  in the printed order over the bits that exist - for that map it turns out to be
  `rows = (x[2], x[3])`, `columns = (x[0], x[1])`.
- **Do not guess this from the header.** Recover it from the cells: assign the four bits to
  (row-MSB, row-LSB, col-MSB, col-LSB) by testing which of the 24 assignments makes every printed
  `0`/`1` cell agree with the ON/OFF rows, leaving the `d` cells free. Only one assignment survives
  when the map is consistent; if several do, the map is under-determined and any of them is a valid
  reading of the printed table.
- A wrong assignment shifts exactly one bit position and looks plausible: the cover then reproduces
  most cells and misses the ones where the two readings differ - a handful of mismatches, not a
  broken design. When your first cover fails only a few rows, suspect the axis assignment before
  re-minimising.
- → If the bit-to-axis assignment was taken from the header without checking the printed cells,
  **Rule 6 FAIL**.


## Evidence

- **Source and measurement:** This repository's full runs over `tasks_veval` (145 tasks), graded by the official judge. Evidence is for review and is not injected.
- **Development toolchain:** Vivado 2026.1 (`xvlog`/`xelab`/`xsim`), part `xczu3eg-sbva484-1-e`, Swift-1.5-Qwen3.8-27B-GSQ-RCO-IQ3_S_mtp (medium thinking, 16384 output tokens).

- **Class evidence:** Table and map prompts matched 11 of 145. Failures concentrate on axis order (which variable is the high bit), on padding the derived output to the declared width, and on rows that were skipped because they looked inconsistent. The pad-to-width and priority-encoder rules are not about reading a table and are not part of this skill.

| Case | Observation | Outcome |
| --- | --- | ---: |
| Axis read as MSB-first when the table is LSB-first | all rows inverted | L1 |
| Don't-care row coded as a required 1 | extra true minterm | L1 |
| Derived output one bit narrow | high bit stuck at 0 | L1 |
| POS obtained by negating the SOP | complement function, off-set rows wrong | L1 |

## Repair Procedure

1. Re-read the table header: which variable is the high bit of each axis, and in which order the labels run.
2. Rewrite the transcription from the normalized rows, not from the previous attempt: one arm per cell, one verified cell before the rest.
3. Compare row by row; change only the incorrect arm.

## Output Format

Return one complete RTL module. Keep tables, checklists and traces internal; do not append a testbench or an alternative design.

## Behavioral Constraints

- Do not guess a row that is printed as `x`/`-`/`?`.
- Do not reorder the output bits to make the expression shorter.
- Use only the current prompt and local tool feedback: no reference RTL, organizer testbenches, external search or task-identity exceptions.
- One edit, one failure class: while repairing a contract or a structure defect, do not change behaviour.
- A compile pass is not functional correctness; distinguish infrastructure failures from RTL failures.
