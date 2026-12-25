---
type: how-to
title: "Provisioning a Linux host"
description: "Use the provision section to make a supported Ubuntu host Odoo-ready."
tags: [host, provisioning, postgresql]
audience: [developer]
updated: 2026-12-25
---

# Provisioning a Linux host

The optional **provision** section prepares a *Linux* host (bare server, WSL, or container) for Odoo
development. The host releases it supports are declared in the
[support matrix](../reference/support-matrix.md) — **Ubuntu 24.04** — detected from `/etc/os-release`. Any other
host is reported by `check` and refused by `apply` rather than guessed at: earlier versions accepted the whole
apt family, which implied Debian support that was never validated.

```bash
python3 -m odoo_dwg provision      # menu: Check / Apply / Outbound firewall and mail capture
```

## Check (read-only)

`Check host readiness` prints a capability table, changes nothing and **never asks for a password**. It
reports `uv` (every migration step's interpreter comes from it) but never installs it — that is a host
prerequisite, see [wsl-setup](wsl-setup.md#6-only-for-odoo-12-13-or-14-install-uv) or
<https://docs.astral.sh/uv/>. PostgreSQL's
state, port and version come from `pg_lsclusters`: the host's own cluster, on the port it has. On WSL 2 every
distribution shares one network, so a second distribution's cluster gets 5433 while 5432 is another
distribution's server; the check, apply's connection check, new workspaces and migration environments all use
the host's own port. The development role is checked by logging in as it over loopback,
or through `sudo -n`. When neither works, the role row says it could not be checked (WARN), instead of claiming
it is missing. The loopback-auth row asks **PostgreSQL itself** (`pg_hba_file_rules`, which needs `sudo`)
rather than parsing `pg_hba.conf`, so it sees the rules the server actually uses — continuations folded,
`include` files resolved — and warns when every role, `postgres` included, may connect over TCP without a
password:

```
+-------+-----------------------------------------+------------------------------------------------+
| State | Capability                              | Detail                                         |
+-------+-----------------------------------------+------------------------------------------------+
| OK    | Host release                            | Ubuntu 24.04 LTS (noble)                       |
| OK    | Odoo build dependencies                 | all present                                    |
| OK    | PostgreSQL                              | installed and running (port 5432)              |
| OK    | PostgreSQL version                      | 16 (Odoo 20.0 requires 16.0)                   |
| OK    | Development role (odoo)                 | present                                        |
| OK    | PostgreSQL loopback auth                | trust for odoo only                            |
| OK    | wkhtmltopdf                             | wkhtmltopdf 0.12.6.1 (with patched qt)         |
| OK    | Node.js (optional)                      | present                                        |
| INFO  | rtlcss (optional)                       | not installed (only for right-to-left          |
|       |                                         | languages)                                     |
| OK    | uv (interpreters)                       | present — provides 3.8, 3.9, 3.10 …            |
| INFO  | Host python3                            | 3.12                                           |
| INFO  | Outbound firewall — OpenSnitch (optional)| not installed                                  |
| INFO  | Mail capture — Mailpit (optional)       | not installed                                  |
+-------+-----------------------------------------+------------------------------------------------+
```

## Apply

`Apply` requires **root/sudo** and installs only what is missing, through plan → preview → confirm:

- **Odoo build dependencies** — the compiler toolchain and headers behind lxml, Pillow, psycopg2,
  python-ldap, etc. (validated against Odoo's source install).
- **PostgreSQL**, with a development role that may create databases. It is `odoo` unless you say otherwise, the one workspaces
  and migrations connect as. From this machine the role connects **without a password**, and only that role: see
  [why](#why-trust-on-loopback) and [what apply changes in `pg_hba.conf`](#if-apply-stops-at-pg_hbaconf).
- **wkhtmltopdf** — the Odoo-recommended patched build (0.12.6 for Odoo ≥ 15), downloaded for the host
  codename and **verified by SHA-256** before install; a mismatch aborts. After installing, the binary on
  `PATH` is read back and the step fails if it is not the patched one — an unpatched distribution build
  earlier on `PATH` is exactly the state this step exists to fix. 0.12.5, which Odoo recommends up to
  14, is not provisioned. When no verified build is pinned for the host, `apply` says so instead of skipping
  it silently.
- **rtlcss, with Node.js** *(opt-in)*: only needed if users work in a right-to-left language (Arabic, Hebrew,
  Persian…).
  - **What it does:** Odoo runs `rtlcss` only to mirror its CSS for those languages
    (`base/models/assetsbundle.py`). Without it, Odoo logs a warning and serves the stylesheet unmirrored.
  - **Not needed for:** styles themselves, which since Odoo 12 are SCSS compiled in Python.
  - **How it is installed:** without recommended packages. With them, `apt` pulled in 455 packages, a GUI
    terminal among them.
  - **If Node already comes from nvm,** `npm install -g rtlcss` is enough.
- **Outbound firewall — OpenSnitch** *(opt-in)*: denies every outbound connection without a rule, asks in its
  window when that is open, and logs every decision. Odoo may reach only localhost, plus DNS on port 53,
  while the development tools keep their hosts. The package is pinned and verified, the configuration hardened, and the baseline
  rules installed. See [egress-control](egress-control.md).
- **Mail capture — Mailpit** *(opt-in)*: a local SMTP server (`127.0.0.1:1025`) with a web UI (`:8025`). Every
  generated `odoo.conf` sends mail there, so it is read and never delivered. See
  [egress-control](egress-control.md#mail-capture).

When the plan ends, apply **reads the opt-in services' state back** and prints it. `systemctl restart`
returns as soon as a unit's process is forked, so a daemon that exits a second later would otherwise leave
every step reporting success. If you see *"A service is installed but not running"*, run
`systemctl status opensnitch` (or `mailpit`) — for the firewall in particular, not running means either an
unfiltered host or, if it died after installing its queue rules, one with no outbound connectivity at all (on WSL, always an unfiltered one).

## Why `trust` on loopback

`provision apply` lets the development role connect from `127.0.0.1` / `::1` without a password. That is a
deliberate choice for a local development box — nothing to generate, store or leak — and it is why the generated
`odoo.conf` carries no `db_password`. It is **not** a setup for a shared or remote PostgreSQL. If you need
password authentication, do it by hand: `ALTER ROLE odoo WITH PASSWORD '...'`, change those two `pg_hba.conf`
lines from `trust` to `scram-sha-256`, reload PostgreSQL, and add `db_password` to each `config/odoo<major>.conf`
yourself.

## If apply stops at `pg_hba.conf`

`pg_hba.conf` says who connects to PostgreSQL and how. Apply adds a line for the development role, and puts back to
`scram-sha-256` any rule that lets **every** role in without a password: with one of those, any user of the machine becomes
`postgres`. Then it asks PostgreSQL whether that is what it has, and stops, naming the file and the line, if it is not:

| It says that | Do |
|---|---|
| the file has something it does not rewrite: `include`, a line continued with `\`, a quoted database, `@file`, or a list with blanks | Write that rule on one plain line, or put the included rules in the file, and apply again |
| PostgreSQL could not read a rule | Correct that line. PostgreSQL goes on with the **previous** rules until you do |
| a rule still lets every role in, or names roles by group (`+…`) or pattern (`/…`) | Change `trust` to `scram-sha-256` in that rule, or name the roles |
| another rule comes before the role's | Move that rule below, or make it narrower |

The check says **unknown** when it cannot ask: PostgreSQL is stopped, or there is no `sudo`. The exact rules are in
[the specification](../../openspec/specs/provision-apply/spec.md).

## Official references

- Odoo source install (dependencies, PostgreSQL role): <https://www.odoo.com/documentation/18.0/administration/on_premise/source.html>
- wkhtmltopdf (which build to use): <https://github.com/odoo/odoo/wiki/Wkhtmltopdf>
- Supported versions / PostgreSQL: <https://www.odoo.com/documentation/18.0/administration/supported_versions.html>

## Next: your first workspace

With the host ready, create a workspace: `python3 -m odoo_dwg workspace` → **New (quick)**. It clones the
versions you name, builds a venv for each, and writes the config, scripts and editor files. The workspace's
own `README.md` then tells you how to create its database and start Odoo; the layout and every convention
are in [workspace layout](../workspace/layout.md), and every menu action in [commands](../reference/commands.md).
