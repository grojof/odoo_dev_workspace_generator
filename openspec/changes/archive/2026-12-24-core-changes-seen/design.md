# Design

## What a package is, from the packages

Read in the `.deb` of nightly.odoo.com for 12.0 and 14.0 to 19.0, and in the 18.0 source archive:

- `odoo/release.py` ends with `version += '-<date>'`; from 16.0 also with `repos_heads`, the commit of `odoo`,
  `enterprise` and `design-themes`. Without those lines the file is the repository's, in the six series compared.
- `setup/package.py` (`_prepare_build_dir`) and `debian/rules` move `addons/*` into `odoo/addons`.
- In the `.deb`, 312 PNG and one ZIP differ from the commit: debhelper's `dh_strip_nondeterminism` rewrites them.
- 30 modules are not in `odoo/odoo`: the themes of `odoo/design-themes`.

## Decisions

- **The modules the repository keeps in `odoo/addons`** are read from the branch head, not listed by hand.
- **The commit a package names is trusted, and still compared**: a file changed after the installation shows.
- **An image that differs in a package is not called a patch**, though a client may have replaced it. It is listed in
  `intake-core-files.tsv`, apart.
- **An archive with only add-ons is `medium`**, not an error: it is a common delivery, and the add-ons do identify the
  commit.
