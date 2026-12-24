# Mailpit's security fixes, on hosts that already have it

## Why

The pinned Mailpit, 1.31.2, lacks the fixes of 1.32.0 (GHSA-379p-g4f4-hq5h) and 1.34.0 (GHSA-v887-64wg-qqc9: a crafted
message stops its SMTP server, and a client's data is what it receives). Moving the pin alone reaches new hosts only:
the check said `OK` for any version.

## What changes

- The pin moves to 1.35.1, with the digest GitHub records for the asset.
- The check warns when the installed version is older, and says how to update it.

## Impact

- `odoo_dwg/{egress,provisioning,i18n}.py`, `docs/host/egress-control.md`.
