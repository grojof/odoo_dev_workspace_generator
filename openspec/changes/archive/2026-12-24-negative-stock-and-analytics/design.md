# Design

## Which layer owes the missing units

`_run_fifo_vacuum` reads only layers with `remaining_qty < 0` **and a stock move**, and corrects by the layer's own
`unit_cost`. The layer the alignment adds has no move, so it cannot owe them.

- **Rejected: giving that layer a move.** A return takes its cost from the layers of the move it returns.
- **Rejected: leaving the product as OpenUpgrade left it.** Its deliveries owe nothing there either: same wrong cost.
- **A delivery at another cost** would be corrected by the wrong amount. The product is aligned, as before, and listed.
