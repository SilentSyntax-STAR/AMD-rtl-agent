# BCD cascade template

A packed decimal counter: `N` digits of `W` bits each, every digit holding `0..radix-1`, the whole
vector incrementing by one on each enabled edge and rolling over at the top value.

## Invariant

Digit `i` advances only when **every digit below it** is at its terminal value on this edge - not
just its immediate neighbour. Encode that as a chain of enables computed from the **current** value;
the chain is combinational, never registered (a registered enable is the carry of the previous
cycle).

## Minimal skeleton

```verilog
// chain[i] = "digit i is at its terminal value AND every lower digit is too"
assign chain[0] = (q[0*W +: W] == RADIX-1);
assign chain[i] = (q[i*W +: W] == RADIX-1) && chain[i-1];
// update: digit i moves only when chain[i-1]; otherwise it holds
```

- Digit 0 always advances; a digit that is not enabled keeps its value and never resets itself.
- If the prompt exposes the per-digit carries as outputs, publish the same `chain` expressions.
- Reset kind, polarity and value come from the prompt, not from this template.

## Check before finishing

- [ ] every `chain[i]` for `i > 0` references `chain[i-1]`;
- [ ] comparisons use the pre-edge value (non-blocking update in the same block);
- [ ] every digit stays inside `0..radix-1`.
