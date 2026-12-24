# What a neutralised copy still did

## Why

- **Peppol.** From 17.0 on its mode is a parameter whose absence means production (`_get_peppol_edi_mode`). Odoo's
  `neutralize.sql` inserts it; the rule here only updated it, and the check passed. A company with no proxy user yet
  would have registered for real from a copy.
- **Website domains.** OpenUpgrade 15.0 adds `https://` to the domains it finds, but a neutralised copy has none. The
  restore then wrote 12.0's value, which 18.0 matches with no website.
- **The mail capture** clones the first mail server. With a certificate, or an owner in 19.0, a constraint of Odoo's
  refused the clone.
- **Calendars.** A rule that emptied the token no longer found the row to stop its synchronisation.

## What changes

- The Peppol mode is added when missing, and its absence is reported.
- A domain recorded before 15.0 comes back with its scheme from 15.0 on.
- The clone drops the certificate, the limit of senders and the owner.
- A rule chooses its rows before it changes any.

## Impact

- `odoo_dwg/{neutralise,egress}.py`.
