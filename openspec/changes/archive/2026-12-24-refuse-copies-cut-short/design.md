# Design

## Telling a restore that ended with errors from one that did not end

`pg_restore` exits with 1 in both cases when a worker dies, and with 137 when it is killed. Its last line is the
difference: `errors ignored on restore: N`, which it writes only at the end. `LC_ALL=C` keeps it in English.

- **Rejected: `--exit-on-error`.** Client dumps have harmless errors, and each has to be classified.

## Links over what is there

`cp -alf` replaces a file by a link to the reference's. In a filestore the name is the hash of the content, so a file
can only replace its equal. What the steps added is not removed: a checkpoint restored later needs it.
