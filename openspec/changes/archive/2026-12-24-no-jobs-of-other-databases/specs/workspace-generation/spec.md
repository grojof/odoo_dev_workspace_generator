## MODIFIED Requirements

### Requirement: Development posture in the generated odoo.conf

Each generated workspace `odoo.conf` SHALL be a development configuration:
- `http_interface = 127.0.0.1`, so an instance is reachable from the host only;
- `workers = 0`, so Odoo runs threaded and a debugger can attach;
- `max_cron_threads = 1` up to 18.0, where a threaded server runs the scheduled jobs of the databases it has open,
  and `max_cron_threads = 0` from 19.0 on, where it runs those of every database its role owns. The config and the
  workspace's README SHALL say how to run the jobs of one database;
- `dev_mode = qweb,xml`, and never `reload`: reload re-executes the process on a file change, which detaches
  the debugger every generated launch configuration attaches;
- `admin_passwd = admin`, Odoo's database-manager password — a development default, documented as such.

#### Scenario: The debugger is never detached by a reload

- **WHEN** `config/odoo18.conf` is rendered
- **THEN** its `dev_mode` is `qweb,xml` and contains no `reload`, so installing `watchdog` cannot start
  re-executing the process

#### Scenario: Instances listen on loopback only

- **WHEN** any version's config is rendered
- **THEN** it sets `http_interface = 127.0.0.1` and `workers = 0`

#### Scenario: Another client's copy on the same server

- **WHEN** a 19.0 workspace is started, and the same PostgreSQL holds a 19.0 copy of another client
- **THEN** no scheduled job of that copy runs
