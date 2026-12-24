# Design

**Found on disk, not kept in the profile.** The files are written again from the profile on each refresh. A list in
the profile would go on naming a repository moved or deleted by hand, and a profile can come from anyone: it must
not name directories outside the workspace. So `custom_addons` is filled by the workflow and left out of the JSON
in both directions.

**Three levels.** A repository, a submodule of it, and one more (`client/OCA/web`, as Odoo.sh repositories have
them). Modules are not entered, so a module inside another's tests is not found. `setup` is left out: OCA's
repositories have there a link to each of their modules.

**`addons-custom` stays in the path when it is empty**, so that a module dropped there needs no refresh. 19.0 and
later say `invalid addons directory … skipped` meanwhile, and go on.

**Git never asks.** The tool captures the output of its commands, and git asks for a password on the terminal, so
the question would be drawn over the menu or never seen. `GIT_TERMINAL_PROMPT=0` and ssh's `BatchMode` make it
fail with its reason. An address with a password is refused, because git writes it in the clone's configuration.

**Submodules in a step of their own.** On Odoo.sh each private submodule has its own deploy key, so failing on one
is normal, and `git clone --recurse-submodules` would fail with it.

**Only exit code 2 is a missing branch** (`git ls-remote --exit-code`). The migration's plan took any failure for
it, network included, and said it in a line that is only shown with `--verbose`.
