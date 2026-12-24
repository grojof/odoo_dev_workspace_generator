# Design

## One definition of "the step has its code"

The preflight, the driver's coverage and the check after the step answer the same question: the first directory of
that name on the path, unless its manifest says it is not installable. With another answer in the last one, a module
the operator had decided to drop would still stop the run, because its directory is there.

## Before the repairs

The check runs after the step's post hook, which may be the operator's own fix, and before the repairs and the
checkpoint: a failed step leaves none, so the next run starts from the one before it.
