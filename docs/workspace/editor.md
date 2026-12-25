---
type: how-to
title: "Editor integration (official Odoo extension)"
description: "What a generated workspace gives the official Odoo language server, why so little, and the procedure to review its updates and adopt new features."
tags: [editor, vscode, odoo-ls]
audience: [developer, contributor]
updated: 2026-09-20
---

# Editor integration

Generated workspaces are set up for the **official** Odoo tooling: the OdooLS language server
([`odoo/odoo-ls`](https://github.com/odoo/odoo-ls)) and its VSCode extension `Odoo.odoo`
([`odoo/odoo-vscode`](https://github.com/odoo/odoo-vscode)). OdooLS also has official plugins for PyCharm,
Neovim and Zed; they read the same `odools.toml`, so everything below applies to them too.

The integration is deliberately small. OdooLS is under active development — its own README says it is
*"not released in a stable and valid version"* — and it changes monthly. Everything the tool emits is chosen
to survive those releases without regeneration.

## What a workspace gets

| File | Content | Why |
|---|---|---|
| `odools.toml` (workspace root) | One `[[config]]` profile per Odoo version ≥ 14, with `name`, `odoo_path`, `addons_paths`, `python_path` as absolute paths | OdooLS's zero-config detection looks for Odoo *inside* the opened folder; a workspace keeps it in the shared `.repos` cache, often in several versions |
| `.vscode/extensions.json` | Recommends `Odoo.odoo` (plus `ms-python.python` and `ms-python.debugpy`) | The official extension, not a third-party one |
| `.vscode/settings.json` | `"python.languageServer": "None"` | OdooLS analyses Python; Pylance on the same files would duplicate and contradict it. The Python extension stays for debugging and interpreter selection |
| `.vscode/launch.json` | Four debugpy configurations per version, plus prompts for their inputs (see below) | The everyday entry points of Odoo development, each under the debugger |

Pick a profile from the status bar (**Change Configuration**). A single-version workspace has one profile,
selected on its own. **Show Server Configuration (TOML/JSON)** in the command palette displays what the server
actually loaded.

### Debug configurations (F5)

Each version gets four configurations. All four run that version's `odoo-bin` from its venv, in the integrated
terminal, with `justMyCode` off so breakpoints stop in Odoo's code as well as yours:

| Configuration | Arguments | Asks for |
|---|---|---|
| `Odoo <version> (<instance>)` | `-c config/odoo<major>.conf` | — |
| `Odoo <version> shell (<instance>)` | `shell -c … -d <database>`: a Python REPL with `env` bound to the database | database (default: the workspace name) |
| `Odoo <version> upgrade modules (<instance>)` | `-c … -d <database> -u <modules>`, then keeps serving | database, modules (comma-separated) |
| `Odoo <version> test module (<instance>)` | `-c … -d <database> -u <module> --test-enable --test-tags /<module> --stop-after-init` | database, module |

The prompts are `launch.json` `inputs` (`odooDatabase`, `odooModules`, `odooTestModule`), so VS Code asks for
them when the configuration starts. `tools/verify_workspace_versions.py` runs these same configurations from the
generated file, with the prompts answered, on every version:
- **shell:** an ORM query is piped in and must come back.
- **test module:** `barcodes`' tests must run and pass.
- **upgrade modules:** the server must serve `/web/login`.

**Odoo 12 runs tests only on a database with demo data.** Its loader skips them otherwise
(`odoo/modules/loading.py`: "launch tests only in demo mode"), so the test configuration exits cleanly
having run nothing. From 13 on, tests run either way.

Deliberately not included:
- **Auto-reload:** Odoo's `reload` re-executes the process, which detaches the debugger. The generated
  `odoo.conf` therefore sets `dev_mode = qweb,xml` and never `reload`, so installing `watchdog` (which Odoo's
  requirements do not include) cannot silently start detaching it.
- **Attach, `scaffold` and the other subcommands:** they are rarely debugged, and each would add one more
  entry per version to the picker.

### What is deliberately *not* emitted

- **Any key beyond the four minimal ones.** The schema OdooLS validates against is strict
  (`additionalProperties: false`): one unknown key makes the whole file invalid. Anything else — diagnostics,
  stubs, languages — is yours to add below the generated profiles.
- **Template variables** (`${workspaceFolder}`, `$version`, `${detectVersion}`, `$autoDetectAddons` …). They
  encode the directory layout into rules that have already changed once (1.5.0 rewrote auto-detection); the
  generator knows the answers outright.
- **Keys documented as applying from a given release** — for instance the 1.5 JavaScript options
  (`disable_javascript`, `ts_check`, `tsserver_command`). They appear in the wiki before they appear in a
  *stable* schema, and emitting one would break every install still on the stable channel.
- **A `jsconfig.json`.** From 1.5 OdooLS runs its own `tsserver` over the JavaScript and OWL templates declared
  in the manifests' asset bundles. A static `jsconfig.json` would start VSCode's built-in TypeScript on the same
  files in parallel, and its path aliases would follow Odoo's internal JS layout, which shifts between versions.
  Until 1.5 leaves beta, the stable 1.4 channel has no JavaScript support from OdooLS.
- **Profiles for Odoo 12 and 13.** OdooLS refuses versions below 14. The file names the skipped versions in a
  comment; a workspace with no supported version gets no `odools.toml`.
- **The core `addons` directory in `addons_paths`.** In an editor OdooLS adds `<odoo_path>/addons` by itself,
  and it does not deduplicate: listing it would load core twice. *Consequence for the one-shot CLI*
  (`odoo_ls_server --parse`), which does not add it: pass `-a <odoo_path>/addons` yourself, exactly as the
  official CLI documentation instructs.
