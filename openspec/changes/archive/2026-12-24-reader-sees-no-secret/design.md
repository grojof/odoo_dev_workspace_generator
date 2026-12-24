# Design

## Wide by name, with exceptions by table

A column hidden for nothing gives a permission error; a secret left out says nothing. So every `*_key` is hidden, and
the ones that only name a record, which the audits read, are listed.

## Hide the view, not its column

`pg_depend` says which columns a view reads, not which of its own they end in. A whole row (`to_jsonb(t)`) is not
even there when the view also reads a column, so the stored rule is searched for it.

- **Rejected: `security_invoker`.** It needs PostgreSQL 15 and changes the client's views.

## Other databases

- **Rejected: revoking `CONNECT` from `PUBLIC` on them.** It changes databases of other clients, and each new one
  would be open again.
- **Rejected: a rule in `pg_hba.conf`.** It needs root to protect little: the role reads no data there, and the
  development role, which does, is trusted from the same host.
