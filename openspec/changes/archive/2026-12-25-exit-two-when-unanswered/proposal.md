# A check that did not answer exits 2

## Why

The documentation gives a read-only command three exit codes: 0 clean, 1 found something, 2 could not tell. Interrupted, it
exited 0; after an error, 1. A script took the first for "nothing can act on the outside".

## What changes

Both exit 2. The menus keep theirs. Found while checking the documentation against the code, with two more places where the
code did not do what `command-plan` says, corrected without changing that spec: deleting a database did not show its commands
before asking, and deprecation notices of a successful step were not shown.
