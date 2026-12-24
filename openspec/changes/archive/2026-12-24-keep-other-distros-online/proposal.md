# Keep other WSL distributions online

## Why

WSL 2 distributions share one network. Closing a distribution kills its services without a clean stop, so
OpenSnitch's netfilter hooks stay loaded with nobody reading their queue. The tool sets `FwOptions.QueueBypass`
to `false` (fail closed), and every packet of every other distribution is dropped, loopback included, until WSL
itself restarts.

Reproduced on 2026-12-24 with two fresh Ubuntu 24.04 distributions, WSL 2.5.9 and OpenSnitch 1.8.0. It also showed
that a running OpenSnitch filters the other distributions, which the documentation denied.

## What changes

- On WSL, `FwOptions.QueueBypass` is `true`. Every other host keeps `false`.
- `provision check` expects the value of its host, so an existing WSL installation is reported until the
  firewall is applied again.
- The documentation says that every running distribution is filtered, and what failing open costs.

## Non-goals

- Filtering only the distribution that runs OpenSnitch.
- Changing an installation without the operator applying it.

## Impact

- `odoo_dwg/{egress,planners,provisioning,system}.py`, `workflows/provision.py`, `docs/host/egress-control.md`.
