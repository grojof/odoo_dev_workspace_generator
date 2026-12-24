# Design

## One rule for the columns of many modules

Around thirty modules add their keys to `payment_provider`, and a database has the columns of the ones installed. A
rule applies only if all its columns exist, so this would take a rule per module and version, about a hundred. The
statement goes to `psql -c`, and Linux allows 128 KiB per argument: it had 79 KB, and each rule adds 1.6.

`ModuleColumns` loops in PL/pgSQL over the columns the database has. The check turns it into an ordinary rule with them.

## A value, not an empty one

Odoo empties the keys. The rules write a value that does not work: Odoo refuses to save an enabled provider without
its required fields, and a migration saves them.

## Only who uses it

Odoo puts every payment method in test mode, cash included. The check would then name "Cash" as something that can act.
A rule changes only the rows with the key or the address of that terminal.

## What verifies it

`tools/verify_neutralise_sources.py` compares both ways: every column of the rules is in a cited file, and every one that
Odoo's own files write is in the rules or declared as not a credential.
