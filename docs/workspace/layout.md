---
type: reference
title: "Workspace layout"
description: "The directory structure odoo_dwg generates for a client workspace and the shared repo cache."
tags: [workspace, layout, venv]
audience: [developer]
updated: 2026-12-25
---

# Workspace layout

`odoo_dwg` keeps two things in `~/odoo-workspaces`: one directory **per client**, and the clones of Odoo and OCA, which all
clients **share**. Each version takes several GB. To keep them on another disk, make `~/odoo-workspaces` a symbolic link.

```
~/odoo-workspaces/
├── .repos/                              # shared cache (one clone per version)
│   ├── odoo-18.0/  ocb-18.0/  ...       # git clone --depth 1 --branch <ver> --single-branch
│   └── oca/<repo>-<ver>/ ...            # OCA repos on the matching branch
└── <name>/                             # a client workspace
    ├── addons-custom/                   # your modules, and repositories with modules inside
    │   └── odoo<major>/<repo>           # a client's repository, on that version's branch
    ├── addons-oca/odoo<major>/<repo>    # per-version symlinks into .repos/oca
    ├── config/odoo<major>.conf          # one config per version
    ├── .venv/odoo<major>/               # one virtualenv per version
    ├── scripts/setup_venv.sh            # (re)build every venv + install requirements
    ├── scripts/run-odoo<major>.sh       # launch one instance
    ├── .vscode/                         # tasks / launch (serve, shell, upgrade, test) / settings / extensions
    ├── <name>.code-workspace
    ├── odools.toml                      # official Odoo language server profiles (Odoo >= 14)
    ├── workspace.json                   # saved profile (used by the manage flow)
    └── README.md                        # full context for humans and AI assistants
```

## Conventions

- **Instance name**: `odoo<major><name>` (e.g. `odoo18acme`).
- **Per-version HTTP port**: `http_port_base + step` per major, ordered by major, so versions never collide
  (e.g. base 8069 → 8069 / 8079 / 8089). The live-chat/bus port is `http_port + 1000`.
- **Composed `addons_path`** (precedence): the directories of `addons-custom` with modules (see below) → each
  OCA repo (via its per-version symlink) → the shared Odoo or OCB `addons`.
- **Venv ready marker**: `.venv/odoo<major>/.odwg-ready`, written once every install in that venv finished.
  A build is skipped on the marker, never on the directory, so an interrupted build is redone.
- **Development posture in every generated `odoo.conf`**: `http_interface = 127.0.0.1` (the instance is not
  reachable from outside the host), `workers = 0` (threaded, so the debugger attaches), `max_cron_threads = 1` up to
  18.0 and `0` from 19.0 on (see below), `dev_mode = qweb,xml` (never `reload`, which would re-execute the process and detach the
  debugger), `admin_passwd = admin` (Odoo's database-manager password — a development default; change it
  before exposing the instance anywhere), and SMTP pointed at the local mail capture.

## Start Odoo

The workspace's own `README.md` has these commands with its names and ports:

```bash
cd ~/odoo-workspaces/<name>
createdb -h 127.0.0.1 -p <db_port> -U odoo <database>
bash scripts/run-odoo18.sh -d <database> -i base   # the first time: installs Odoo in the empty database
bash scripts/run-odoo18.sh -d <database>           # afterwards
```

In VS Code, **F5** starts it under the debugger. The workspace is set up for the official Odoo extension
([editor](editor.md)).

## Official Odoo or OCB

[OCB](https://github.com/OCA/OCB) (Odoo Community Backports) is OCA's branch of each Odoo version, with fixes that
official Odoo does not have. Work on the one your client runs in production.

A new workspace asks for it, and **Manage → Change between Odoo and OCB** changes it later, for all the workspace's
versions. Afterwards:

- stop the instances you had running;
- in each database you keep, update every module once (`-u all`): views and data are only read again when a module is
  updated.

A new database on OCB has fewer modules than on official Odoo, because OCB
[does not install some by itself](../migration/environment.md#official-odoo-or-ocb).

## The client's repositories

Odoo looks for modules exactly one level inside each directory of `addons_path`. With a repository cloned in
`addons-custom/<repo>`, Odoo does not see its modules when only `addons-custom` is named: it says
`invalid module names, ignored`, or nothing, and installs nothing.

The generated files name every directory under `addons-custom` that holds a module, down to three levels, so
these all work:

| Where the module is | For |
|---|---|
| `addons-custom/<module>` | every version of the workspace |
| `addons-custom/<repo>/<module>` | every version |
| `addons-custom/<repo>/<submodule>/<module>`, as on Odoo.sh | every version |
| `addons-custom/odoo18/<module>`, `addons-custom/odoo18/<repo>/…` | 18.0 only, and before the others |

**Manage → Add a client's repository** is the short way. It asks for the address and for the branch of each
version, clones each one in `addons-custom/odoo<major>/<repo>` with its submodules, and updates the files. It
never asks for a password: git must already have access (`git ls-remote <address>` in the same terminal
answers without asking).

If you clone or move a repository by hand, run **Manage → Refresh generated files** after it. The clones of
the client's repositories are yours: no action of the tool pulls or changes them. Only **Delete this workspace**
deletes them, and only if everything in them is pushed.

## What the add-ons need

**Python libraries.** After Odoo's own requirements, each venv gets the ones in the `requirements.txt` of the
workspace's OCA and client repositories. What Odoo asked for stays at its version: a library that needs another
one is said (`[WARN]`) and left out. *Refresh shared repos* and the actions that add a repository install what is
new.

**Manage → Check what the client's modules need** answers what Odoo tells one error at a time when you install
them, per version:

- the modules they depend on, directly or not, that are in none of the workspace's directories. When a clone of
  the shared cache has one, it says which OCA repository to add;
- the Python libraries they declare and the venv does not have. It offers to install them.

It runs by itself after adding a client's repository. Run it again after rebuilding a venv if those libraries are
in no `requirements.txt`: only the check installed them.

## A client's copy in the workspace

**Manage → Restore a client's copy, neutralised** takes a backup of the client's database and leaves it ready to
open. It asks for the backup and for a name, and it knows these formats by their content:

| Backup | Where it comes from |
|---|---|
| `.zip` with `dump.sql` | Odoo's database manager and Odoo Online (*Download Backup*). It usually brings the filestore |
| `.dump` | `pg_dump -Fc` |
| `.sql`, `.sql.gz` | `pg_dump` in plain format |

The workspace must have the Odoo version of the backup. The copies of Odoo Online's
intermediate versions (`saas~…`) cannot be opened here: a workspace only has whole ones.

If the filestore does not come in the backup, it asks for its archive (`.zip`, `.tar`, `.tar.gz`). Without it
the copy has no attachments or images.

Odoo does not see the database until the end: the tool restores it, [neutralises it](../migration/production-copies.md#neutralising-a-copy-of-production),
checks that nothing in it can act on the outside, and only then shows it. If something fails half-way, no Odoo runs
its scheduled jobs, and the tool says how to delete it.

At the end it names:

- the modules installed in the database that the workspace has no code for, such as Enterprise's. Add their
  repositories before you open it;
- the errors of the restore that may matter. All of them are in `logs/restore-<database>.stderr`.

It never replaces a database or a filestore that exists. The users and passwords of the copy are the client's.

A plain dump is a script that `psql` runs, and could carry commands for the shell. They are refused, as Odoo's own
restore does ([`\restrict`](https://www.postgresql.org/docs/current/app-psql.html)). This needs a `psql` updated
after August 2025; with an older one it stops and says so.

## Removing what you no longer need

- **Manage → Remove an OCA repository** takes it out of the workspace and says which of the client's modules then
  lack something. Uninstall its modules first in the databases you open here.
- **Manage → Delete a database and its files** deletes a copy with its attachments, once you type its name. The list has
  every database of the PostgreSQL role, those of other workspaces and migrations included. It refuses one in use or not of Odoo,
  and warns if it was never neutralised, because it may not be a copy.
- **Manage → Delete this workspace** deletes its virtualenvs, its generated files and the clones of the client's
  repositories. Databases and shared clones stay.

A workspace is not deleted while something is only there. The tool names it:

- changes without a commit, commits that were not pushed, in any branch, or changes kept with `git stash`;
- files that git ignores, except `node_modules` and what Python and its tools keep to go faster;
- modules and files of `addons-custom` in no repository.

Files that the tool did not make, such as your notes, stay where they are.

## Updating an existing workspace

When the tool generates better files than it did when a workspace was created (new debug configurations, a
fuller README), run **Manage → Refresh generated files**. It rewrites only the generated files whose content
changed, keeping each previous version as `<file>.bak-<date>`, so hand edits are never lost; copy back what you still
want. Each venv's interpreter is read from its `pyvenv.cfg`, so a version built on `uv` stays on `uv`. Addons,
venvs, clones and databases are not touched. Each refresh keeps its own dated backups; delete them once you
have what you need.

## Scheduled jobs from 19.0 on

Up to 18.0, a server started like this runs the scheduled jobs of the databases it
has open. From 19.0 on it runs those of **every** database its PostgreSQL role owns
([`cron_database_list`](https://github.com/odoo/odoo/blob/19.0/odoo/service/server.py)), including copies of other
clients that nobody opened, so they are off. **In a 19.0 workspace made before version 0.4.0, run *Refresh generated files***:
until then they are on. To test one, use *Run Manually* in *Settings > Technical > Scheduled
Actions* (developer mode), or start the server for one database: `bash scripts/run-odoo19.sh -d <database> --max-cron-threads=1`.

## Shared clones are shallow

The Odoo and OCA clones in `<base>/.repos` are made with `--depth 1`: a development workspace never reads the
branch history, and it is most of a clone's size (an Odoo branch is about 5 GB with history, about 1 GB without).
**Refresh shared repos** keeps working on them. If you need `git log` or `git blame` on the Odoo source, fetch
the history once:

```bash
git -C ~/odoo-workspaces/.repos/odoo-18.0 fetch --unshallow
```

Clones made before shallow cloning became the default are left as they are.

## What each version's virtualenv uses

On Ubuntu 24.04 (host `python3` 3.12), with the interpreter the tool picks by default. The generation plan and
`setup_venv.sh` apply the same rules. Every row was built and started by
[`tools/verify_workspace_versions.py`](../project/maintenance.md#every-odoo-version-built-and-started).
- `base` installed with no errors.
- Each debug configuration in the generated `launch.json` worked: the shell answered an ORM query, a module's
  tests ran and passed, and the upgrade configuration served the login form.

| Odoo | Python | setuptools rule | setuptools resolved | Requirement changes |
|---|---|---|---|---|
| 12.0 | 3.8 (`uv`) | `<58` | 57.5.0 | `python-ldap==3.1.0` instead of `pyldap==2.4.28` |
| 13.0 | 3.8 (`uv`) | `<58` | 57.5.0 | — |
| 14.0 | 3.8 (`uv`) | `<81` | 75.3.4 | — |
| 15.0 | 3.12 (host) | `<81` | 80.10.2 | — |
| 16.0 | 3.12 (host) | `<81` | 80.10.2 | — |
| 17.0 | 3.12 (host) | unpinned | 84.2.1 | — |
| 18.0 | 3.12 (host) | unpinned | 84.2.1 | — |
| 19.0 | 3.12 (host) | unpinned | 84.2.1 | — |
| 20.0 | 3.12 (host) | unpinned | 84.2.1 | — |

Why each rule exists:

- **Python:** a version runs on the host `python3` when it is inside that version's range in the
  [support matrix](../reference/support-matrix.md), which also declares every range. Odoo 14's maximum is below 3.12. Odoo
  12 and 13 state no maximum, but their pinned `gevent` does not build on 3.12. All three default to the
  recommended `uv` interpreter, and you can still pick another one when generating.
- **setuptools `<58` (≤ 13):** `vatnumber==1.2` still passes `use_2to3`, which setuptools 58 removed. setuptools
  below 58 also still ships `pkg_resources`.
- **setuptools `<81` (14–16):** Odoo imports `pkg_resources` at startup, and setuptools 81 removed it. 17 and
  later do not import it, and they start without it.
- **`python-ldap` for Odoo 12:** the branch pins `pyldap==2.4.28`, a fork PyPI marks "DEPRECATED; use
  python-ldap instead", which does not build on `uv`'s Python 3.8. `python-ldap==3.1.0` is what Odoo 13 pins for
  the same `ldap` module. The shared clone's `requirements.txt` is not modified.

"setuptools resolved" is whatever pip picked within the rule on the date in this page's header, not a pin.

A venv built before this rule (Odoo ≤ 16 on Python 3.12 got setuptools 81+) fails at start with
`ModuleNotFoundError: No module named 'pkg_resources'`; fix it with
`.venv/odoo<major>/bin/pip install 'setuptools<81'`, or rebuild the venv.

## Sources

The clone command, `addons_path`, and `odoo.conf` keys follow the official Odoo documentation:

- Source install: <https://www.odoo.com/documentation/18.0/administration/on_premise/source.html>
- CLI / `odoo.conf` reference: <https://www.odoo.com/documentation/18.0/developer/reference/cli.html>
