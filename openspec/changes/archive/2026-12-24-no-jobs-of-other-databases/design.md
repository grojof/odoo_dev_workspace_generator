# Design

## No jobs, rather than a named database

- **Rejected: `db_name = <workspace>`.** It limits the jobs, but also the databases the login page and the database
  manager list, and Odoo creates that database at the first start. A workspace often has several.
- **Rejected: a role per workspace.** It isolates best, but changes how every existing database is owned.
