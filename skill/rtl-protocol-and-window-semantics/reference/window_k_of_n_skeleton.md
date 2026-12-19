# Window templates (fixed-size / sliding / k-of-N)

All three share one invariant: **once the window is open, every clock edge consumes exactly one
sample.** Never insert a cycle that only displays a result.

## Fixed-size window (N samples, no overlap)

```verilog
// the result cycle is also sample 1 of the next window, so RESULT has START's arms
START:  next = s ? C1 : START;
C1:     next = s ? C2 : START;
C2:     next = s ? RES : START;   // the N-th sample is consumed here as well
RES:    next = s ? C1 : START;    // same arms as START: no gap
assign z = (state == RES);
```

- Count the loop: `START -> ... -> RES -> START` must be exactly N edges. One extra state is one
  idle bubble - merge it into `START`.
- The result state must have an **input-dependent** transition, never one unconditional edge.

## Sliding window (overlap allowed)

State = length of the longest suffix of the consumed input that is still a prefix of the pattern.
A partial mismatch drops only the part that cannot be reused, and a new `p0` self-loops when it can
still start the next match (see SKILL.md Rule 2).

## k-of-N counting window

Count the samples that satisfy the condition inside the window and compare once at the end. Keep
the counter in the state encoding when `k` is small, in its own register when `k` is large. The
verdict cycle is also sample 1 of the next window - do not add an extra bubble.

## Check before finishing

- [ ] the loop length equals the window length, or the suffix logic is written out;
- [ ] the verdict cycle reads the input and takes the next window's first sample;
- [ ] there is no empty cycle between two windows.

---

# Four worked shapes (adapt the names, keep the structure)

The four cases below are the ones a window/sequence prompt can fall into. Pick the one the prompt
describes, copy its **shape**, and fill in the pattern, the window length and the output decode.

## A. Adjacent fixed windows (no gap, N samples, verdict on the next cycle)

```
loop: PUBLISH -> S1 -> S2 -> ... -> SN -> PUBLISH        (N + 1 states)
```

```verilog
// PUBLISH is sample 1 of the next window AND the verdict cycle
S_IDLE:  st <= trig          ? S1 : S_IDLE;      // trigger state: does NOT pre-assume sample 1
S1:      st <= S2;  k <= in;                     // sample 1
S2:      st <= S3;  k <= k + in;                 // sample 2
// ... one state per remaining sample ...
SN:      st <= PUB;                              // sample N (the verdict is computed here or in PUB)
PUB:     st <= in ? S2 : S1;                     // <-- reads `in`: takes sample 1 of the next window
assign z = (st == PUB) && (verdict_from(k, in));
```

- `S1 -> ... -> SN -> PUB` is exactly `N` edges; adding one more state loses one sample per window.
- The last sample state must not be followed by an extra "decide" state.

## B. Separated fixed windows (an explicit gap is allowed)

```verilog
S_IDLE:  st <= trig ? S1 : S_IDLE;
S1:      st <= S2;  k <= in;
S2:      st <= SN;  k <= k + in;
SN:      st <= PUB; k <= k + in;                 // window closed, verdict ready
PUB:     st <= GAP;                              // publish; the input is NOT sampled here
GAP:     st <= trig ? S1 : S_IDLE;               // the stated gap consumes its cycles
```

- Only this shape is allowed to ignore the input for a cycle, and only because the prompt states it.

## C. Overlapping sequence detection (a match may share bits)

```verilog
// state = length of the longest suffix that is still a prefix of the pattern
S0: st <= in ? S1 : S0;                          // first pattern bit matches
S1: st <= in ? S2 : S0;                          // next expected bit matches, else restart
S2: st <= in ? S3 : S1;                          // a partial match falls back to the reusable prefix
S3: st <= (in ? S2 : S0);                        // match here; the tail may start the next match
assign z = (st == S3);
```

- After a match the machine goes to the **reusable suffix state**, never straight to `S0`.
- `pattern = 100`, stream `111001`: the match starts inside the previous tail, which needs this shape.

## D. Non-overlapping sequence detection (reset after a match)

```verilog
S0: st <= in ? S1 : S0;
S1: st <= in ? S2 : S0;
S2: st <= in ? S3 : S1;
S3: st <= S0;                                    // match: consume nothing more, restart cleanly
assign z = (st == S3);
```

- Here resetting to `S0` is correct **because the prompt says the next match starts after this one**;
  the same code on an overlapping prompt misses every occurrence that shares bits.

## Choosing between them

| The prompt says | Shape |
| --- | --- |
| "next N cycles, and so on", "continuously", "back-to-back" | A |
| "then wait one cycle", "after N idle cycles", "with a gap" | B |
| "pattern", "sequence", "detect 100", "may overlap" | C |
| "non-overlapping", "after a match restart", "the next match starts after this one" | D |
| nothing about spacing | A for a counting window, C for a pattern matcher |

## Check before finishing (all four shapes)

- [ ] the trigger state goes to the state that takes sample 1, not to one that assumes its value;
- [ ] in shape A every state inside the loop reads the input, `PUB` included;
- [ ] the verdict is computed from `(running value, current sample)`, without an extra decide state;
- [ ] the loop length equals the window length (A, B) or the fallback table is written out (C, D).
