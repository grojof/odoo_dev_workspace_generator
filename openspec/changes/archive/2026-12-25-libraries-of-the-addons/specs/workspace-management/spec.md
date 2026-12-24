## ADDED Requirements

### Requirement: Check what the client's modules need

The system SHALL offer, for an existing workspace, an action that follows the `depends` of every module under
`addons-custom`, per version, over that version's add-ons directories, and names each module that is in none of
them and who asks for it. When an OCA repository of the shared cache has it, it SHALL name the repository. It SHALL
ask the version's venv, as Odoo does on installing them, for the Python libraries those modules declare, and name
the missing ones and the ones at another version. It SHALL offer to install the missing ones, constrained to what
the venv has, and SHALL NOT change anything else.

#### Scenario: A client's module that needs an OCA module and a library

- **WHEN** a client's module depends on `partner_firstname`, whose repository the workspace does not have, and
  declares the library `pyfiglet`, which the venv does not have
- **THEN** the check names both, and offers to install `pyfiglet`
