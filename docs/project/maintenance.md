---
type: how-to
title: "Keeping the tool current"
description: "For maintainers: what may move outside this repository, how to check it, and what to do when it does."
tags: [maintenance, verification, versions]
audience: [contributor]
updated: 2026-12-25
---

# Keeping the tool current

For those who maintain `odoo_dwg`. Some facts it relies on change without anyone touching this repository. Each has a script that
checks it, and none runs by itself. Run them before a release, and every few months.

| What may move | Check |
|---|---|
| Python and PostgreSQL per Odoo version | `verify_support_matrix.py` ([support matrix](../reference/support-matrix.md#re-verifying-this-page)) |
| Whether each version still builds and starts | `verify_workspace_versions.py` ([below](#every-odoo-version-built-and-started)) |
| The Odoo editor extension | `verify_odools_config.py` ([below](#the-odoo-editor-extension)) |
| OpenSnitch and Mailpit | `verify_egress_pins.py` ([below](#the-firewall-and-mail-capture-versions)) |
| What Odoo and OCA change when a copy is neutralised | `verify_neutralise_sources.py` ([CONTRIBUTING](../../CONTRIBUTING.md)) |

## Every Odoo version, built and started

Unit tests prove the plan; only a real host proves that each venv builds and Odoo starts. The pins above were
found that way: an Odoo 15 venv failing on F5, then a build of every version from 12 to 19. To repeat it and
refresh the table above:

```bash
python tools/verify_workspace_versions.py              # every supported version
python tools/verify_workspace_versions.py 12.0 15.0    # only these
python tools/verify_workspace_versions.py --keep       # keep the workspace to inspect a failure
python tools/verify_workspace_versions.py --yes        # apply without the interactive confirmation
```

It generates a throwaway workspace `verifyall` through the tool's own plan, with each version on the
interpreter the tool picks by default. It previews the plan and applies it only after you type `yes`. For each
version it reports the venv's Python and setuptools and installs `base` and `barcodes`, with demo data, into a new database
`verifyall_<major>`. It then runs the generated debug configurations from `.vscode/launch.json` with their
prompts answered:
- **shell:** an ORM query piped in must come back.
- **test module:** `barcodes`' tests must run without failures.
- **upgrade modules:** the server must serve the `/web/login` form.

Afterwards it removes the workspace, its databases and
filestores, and only the shared clones it had to create. It needs network, PostgreSQL with the development role
(`provision apply`) and `uv`, and takes about 15 minutes when nothing is cached.

**When to run it:** after a setuptools or pip major release; when `uv` changes the Python builds it provides;
when a new Odoo version or a new host Python enters the [support matrix](../reference/support-matrix.md); and before a
release.

**When a version fails**, rerun only that version with `--keep` and read the failing step in the output.
- **The build fails:** it is almost always one pinned requirement that no longer builds.
- **The start fails:** it is almost always a removed API such as `pkg_resources`.

Fix it the way the existing cases were fixed, in one place in `models.py`, so the plan and `setup_venv.sh`
agree:
- a setuptools bound in `setuptools_requirement`;
- a substitute in `REQUIREMENT_SUBSTITUTES`, but only for a project that its maintainers deprecated in favour
  of a named successor;
- an interpreter default in `resolve_interpreter`.

Record the evidence in the change's `design.md`.

## The Odoo editor extension

A review answers two questions: *does what we emit still work*, and *is there something new worth emitting*.
The first must be answered before a generated file can break; the second is a decision, never automatic.

### 1. Run the check

```bash
python tools/verify_odools_config.py
```

Run it when the extension announces an update, before changing what `templates.render_odools_toml` emits, and
every few months otherwise. It needs the network, is not part of the test suite, and never edits anything.

It reads the **latest stable** release of `odoo/odoo-ls`, downloads that release's `config_schema.json` asset,
and reports:

| Section | Meaning | Action |
|---|---|---|
| `Emitted keys` — `ok` / `FAIL` | Each key the generator writes, checked against the stable schema: present, and still accepting the type we write | Any `FAIL` exits non-zero and **must** be fixed (step 3) |
| `Keys the generator does not emit` | Everything else the stable schema accepts | Candidates only — read them, adopt nothing by default |
| `Changelog since <reviewed>` | Every release note newer than `ODOOLS_REVIEWED_VERSION`, tagged `<stable>` or `<prerelease>` | Read them; this is where new behaviour and new keys are announced |

Prereleases are reported but never judged: their keys are not safe to emit until a stable schema has them.

### 2. Read what changed

For each entry in the changelog, ask:

- **Does it change the meaning of a key we emit** (`name`, `odoo_path`, `addons_paths`, `python_path`)? Then
  the generated file may be wrong even though the check passes — treat it like a `FAIL`.
- **Does it change how core or add-on paths are resolved?** Re-check the `addons_paths` decision above against
  the source (`server/src/core/odoo.rs`, around the handling of `odoo_path` and `load_odoo_addons`).
- **Does it add a stable key the workspace can fill with a fact the generator already knows?** That is the only
  kind of new key worth emitting. Keys that express a *preference* (diagnostics, stubs, languages) stay with
  the operator.
- **Does it change the extension's settings** (for instance something that affects `python.languageServer`)?
  Look at `contributes.configuration` in `odoo/odoo-vscode`'s `package.json` at the release tag.

### 3. Apply the result

| Outcome | What to do |
|---|---|
| A `FAIL`, or a changed meaning | Open a change (`/opsx:propose`), fix the renderer, its tests and this page, and bump `ODOOLS_REVIEWED_VERSION` in the same change |
| A new stable key worth emitting | Same, spec-first: add it to `ODOOLS_KEYS` and to `EMITTED_TYPES` in the check, render it, test it, document it here, bump `ODOOLS_REVIEWED_VERSION` |
| Nothing to adopt | Bump `ODOOLS_REVIEWED_VERSION` (in `odoo_dwg/templates.py`) to the stable release you reviewed, in a small direct commit, so the next review starts from there |
| A feature exists only in a prerelease | Nothing yet. Note it in `docs/project/roadmap.md` if it matters, and revisit when a stable schema carries it |

Existing workspaces pick up a changed `odools.toml` with **Manage an existing workspace → Refresh generated
files**, which rewrites only the files that changed and keeps a dated backup of each.

### Where the facts live, and the traps

Read these at the **release tag**, not at a branch:

| What | Where |
|---|---|
| Releases and their channel | `https://github.com/odoo/odoo-ls/releases` (stable vs *Pre-release*) |
| The schema OdooLS validates `odools.toml` against | the `config_schema.json` asset of each release |
| Release notes | `changelog.md` **and** `changelog_archive.md` at the tag |
| The configuration reference | the wiki page *3. Configuration files* |
| The extension's settings and commands | `package.json` → `contributes` in `odoo/odoo-vscode` at the tag |

Traps, all hit while building this:

1. **`changelog.md` keeps only the latest entry**; every earlier one moves to `changelog_archive.md`. Reading
   one file shows a single release.
2. **Prerelease notes live on the `beta` branch and the prerelease tags only.** `master` and `release` both
   look up to date when they are not.
3. **The wiki documents keys before they are stable.** The 1.5 JavaScript options are in the wiki but not in
   the 1.4.0 stable schema. The schema of a *stable* release is the authority for what may be emitted.
4. **The schema is strict.** An unknown key does not get ignored; it invalidates the file.
5. **The CLI and the editor load core differently** (see [what is deliberately not emitted](../workspace/editor.md)).

## The firewall and mail-capture versions

```bash
python tools/verify_egress_pins.py
```

It needs the network and never changes anything. It checks:

- **OpenSnitch:** the pinned SHA-512 values still match the pinned release's signed `readme.txt.asc`. If `gpg` is
  installed, it also verifies that file's signature. It reports whether a newer release exists.
- **Mailpit:** the pinned SHA-256 still matches the digest GitHub records for the pinned asset. It reports
  whether a newer release exists.

To move to a new release:

1. **Read its release notes.**
2. **For OpenSnitch:**
   1. Download the release's `readme.txt.asc` and the maintainer's key (`gustavo_iniguez_goia.asc`).
   2. Run `gpg --import`, then `gpg --verify readme.txt.asc`.
   3. Check the key's fingerprint against the one pinned in `odoo_dwg/egress.py`.
   4. Copy the `Checksums-Sha512` lines for the `amd64` daemon `.deb` and the UI `.deb`.
3. **For Mailpit:** read the asset's digest with
   `gh api repos/axllent/mailpit/releases/latest --jq '.assets[] | select(.name=="mailpit-linux-amd64.tar.gz") | .digest'`.
4. **Update the pins** in `odoo_dwg/egress.py`, then re-run `tools/verify_egress_pins.py`.
5. **Re-check the configuration.** Compare the new package's `default-config.json` with the [hardened keys](../host/egress-control.md#how-opensnitch-is-configured).
   A renamed key would silently undo a setting.
6. **Re-run the acceptance on the reference host:**
   - the development tools work;
   - an unknown host is denied with the window closed;
   - Odoo is blocked after running for more than a minute;
   - Odoo's mail lands in Mailpit.
