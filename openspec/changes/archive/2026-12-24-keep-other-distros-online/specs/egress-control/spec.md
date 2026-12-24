## MODIFIED Requirements

### Requirement: Hardened daemon configuration

The daemon configuration written by `provision` SHALL set:
- `DefaultAction` to `deny`;
- `ProcMonitorMethod` to `proc`;
- `InterceptUnknown` to `true`, so that connections whose process cannot be found go through the rules and are
  logged, instead of being dropped silently;
- `Internal.FlushConnsOnStart` to `false`;
- `FwOptions.QueueBypass` to `false`, and to `true` on WSL, whose distributions share one network;
- `LogLevel` to `2`;
- `Server.Loggers` to a local syslog logger in `rfc5424` format, so every connection decision reaches the
  system journal whether or not a UI is connected.

Every other key SHALL be left as the package ships it.

#### Scenario: Unruled traffic is denied with the UI closed

- **WHEN** no UI is connected and a process opens a connection that no rule matches
- **THEN** the connection is denied

#### Scenario: Long-running processes stay identified

- **WHEN** a process whose command line contains `odoo-bin` connects to an external host after running for
  more than a minute
- **THEN** the Odoo rule still matches it and the connection is blocked

#### Scenario: Another WSL distribution is closed

- **WHEN** a WSL distribution whose firewall `provision` configured is closed while another one is running
- **THEN** the other one keeps its connections, loopback included

#### Scenario: The check knows the host

- **WHEN** `provision check` finds `FwOptions.QueueBypass` at `false` on WSL, or at `true` on any other host
- **THEN** it reports the setting as not hardened
