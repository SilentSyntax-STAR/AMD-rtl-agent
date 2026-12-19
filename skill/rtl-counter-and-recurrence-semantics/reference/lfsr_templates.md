# LFSR templates

Every bit is recomputed from the previous state plus one or more XOR taps. **Write the mapping
down before the code**: which bit moves where, and which bit receives the XOR.

## Galois (one XOR per tap, all bits shift the same way)

```verilog
// tap positions are 1-based in the prompt; position W is the top bit
q_next      = {q[0], q[W-1:1]};          // everyone shifts right, LSB refills the top bit
q_next[k-1] = q_next[k-1] ^ q[0];        // tap at position k (<W): XOR into the slot that lands at k-1
```

Tap position `k` is **not** the index `k`: after a right shift `q[k]` lands at index `k-1`, so each
tap is written on `k-1`. A tap at position `W` is the feedback into the top bit and is already
covered by the first line.

## Fibonacci (one XOR chain feeding the entry bit)

```verilog
q_next = {q[W-2:0], ^(q & tap_mask)};   // tap_mask has a 1 at every tapped position
```

## Picking the form

- "Galois", "each tap XORed with q[0]" -> Galois; "Fibonacci", "taps XORed and fed into the input"
  -> Fibonacci.
- The two produce the same sequence only for a matched polynomial; **never convert one into the
  other by hand**. The shift direction, the entry bit and the read-out end come from the prompt and
  are checked the same way as the tap mapping.

## Check before finishing

- [ ] every bit has an explicit next value (a comment is enough) and the tap lands on the right slot;
- [ ] the seed comes from the prompt and is not all zero;
- [ ] step it once by hand: compute the first next state from the seed and compare with your
      expression.
