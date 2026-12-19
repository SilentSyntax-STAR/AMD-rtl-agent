# Shift direction quick reference

## Direction table

| prompt says | surviving bits move | vacated bit | expression |
| --- | --- | --- | --- |
| `shifts right`, `towards the LSB` | to a lower index | top | `q <= {in, q[W-1:1]};` |
| `shifts left`, `towards the MSB` | to a higher index | bottom | `q <= {q[W-2:0], in};` |
| `MSB first` (serial in) | first bit ends at the top | bottom | `q <= {q[W-2:0], in};` |
| `LSB first` (serial in) | first bit ends at the bottom | top | `q <= {in, q[W-1:1]};` |

The two forms are mirror images: pick the wrong one and the assembled word comes out reversed, so
every later cycle is wrong.

## Rotate (the outgoing bit re-enters)

| prompt says | expression | which bit ends up where |
| --- | --- | --- |
| `rotates right`, `rotate right by one` | `q <= {q[0], q[W-1:1]};` | every bit moves one place **toward the LSB**; `q[0]` wraps to `q[W-1]` |
| `rotates left`, `rotate left by one` | `q <= {q[W-2:0], q[W-1]};` | every bit moves one place **toward the MSB**; `q[W-1]` wraps to `q[0]` |

- A rotate is a shift whose fill bit is the bit that shifted out; the direction word still decides
  the concatenation. Read the enable/selection code from the sentence - do not assume
  `01` is left because it "looks like" one direction.
- Self-check with one bit: start from a register with a single `1` and see which bit it lands on
  after one enabled edge.

## Entry bit named by the prompt

```verilog
// "S feeds the input of Q[0]"
q[0]     <= S;
q[W-1:1] <= q[W-2:0];
// same as: q <= {q[W-2:0], S};
```

## Shift with feedback (LFSR style)

```verilog
q_next      = q[W-1:1];              // everything drops one index
q_next[W-1] = feedback;              // the vacated top bit
q_next[k]   = q_next[k] ^ q[0];      // one line per tap index
```

For a full LFSR the tap positions are 1-based with position W as the top bit, and each tap XORs the feedback into the slot that lands at index k-1.

## Two-edge check (fastest way to tell the mirror forms apart)

`b0 = 1`, everything else 0: after two edges, where did the `1` land? Compare with the sentence. If
it went the other way, your expression is the mirror of the right one.

## Read-out end

For a delay line the output is the **far** end (the bit that has travelled `W` edges); for a
pass-through it is the neighbour of the entry end. Write the choice in a comment and check it
against any timing row the prompt gives.
