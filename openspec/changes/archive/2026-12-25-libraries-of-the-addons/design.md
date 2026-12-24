# Design

**Odoo's versions win.** The libraries are installed with the venv's own list as constraints (`pip freeze`, `-c`).
Without them, one repository asking for a newer `lxml` or `cryptography` changes what Odoo is tested with. When a
file cannot be installed whole, its lines are tried one by one, so that one library does not lose the rest.

**The files are looked for when the step runs**, not when it is planned: at creation the clones do not exist yet,
and `setup_venv.sh` must see the repositories added after it was written.

**The check asks the venv** with the text the migration driver already uses for each step: the distribution and its
version, and then the import name, as Odoo does.

**Not from the manifests of the OCA repositories.** Their `requirements.txt` is generated from them.

**The name of a missing module is not looked up on the internet.** It may be a client's own, so only the clones of
the shared cache are searched for it.
