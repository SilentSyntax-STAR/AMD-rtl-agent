# Moore / Mealy templates

The form is decided by one sentence in the prompt; once chosen, keep it: a Moore output reads only
the state register, a Mealy output also reads the current input.

| prompt says | form | output depends on |
| --- | --- | --- |
| `Moore`, outputs drawn in the states | Moore | `state` |
| `Mealy`, outputs drawn on the arcs | Mealy | `state` + input |

If the prompt says Moore but the output "seems to need" the input, the state is missing a dimension:
encode that information in the state instead of touching the input.

## Moore skeleton

```verilog
always @(posedge clk) state <= reset ? S0 : next;
always @(*) begin
    next = state;                       // default keeps the block combinational
    case (state) /* every state, every input has a target */ endcase
end
assign out = (state == S_X);            // state only, never registered
```

## Mealy skeleton

```verilog
assign out = (state == S_X) && in;      // valid in the same cycle as the state
```

## Timing

- `assign out = (state == X)` becomes visible in the **next** cycle after the state is entered
  (the state register costs one edge).
- Registering the output once more delays it by another cycle; do that only when the prompt asks
  for a registered output.
- A payload that must be valid together with the flag is captured in the same clocked block, never
  in an extra bubble.

## Check before finishing

- [ ] no input port appears in a Moore output line;
- [ ] every state has a target for every input combination (`default` counts);
- [ ] the state width satisfies `2**W >= number of states`;
- [ ] one-hot next-state logic is an OR per destination bit (SKILL.md Rule 9), not a `case` over
      the state vector.
