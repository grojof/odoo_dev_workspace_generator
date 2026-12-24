## MODIFIED Requirements

### Requirement: What is turned off is a declared catalogue with its sources

Neutralisation SHALL apply a catalogue of rules declared in the tool. Each rule SHALL name the tables and
columns it reads and writes, and the source it derives from. The sources are:
- an Odoo `data/neutralize.sql`, with the versions it appears in;
- an OCA module, with its repository, branch and file.

Where the absence of a parameter means production, as with the EDI proxy (14.0–16.0) and Peppol (from 17.0 on), it
SHALL be added, and its absence SHALL be reported as something that can act. A rule that changes several columns
SHALL choose its rows before the first change.

A rule SHALL apply only where its tables and the columns it reads and writes exist in the database at hand,
so that one catalogue serves every version from 12.0 to 20.0. A rule that does not apply SHALL be reported as
not applicable, not as done. The column a rule names its rows by is not one of them: a table without it is
still neutralised, and its rows are named by id. Where Odoo's own neutralisation deletes a row or a value, a
rule SHALL write an inert value instead, recorded like every other change, so that a restore gives it back.

The catalogue SHALL cover at least:

| Area | What is turned off or switched to test |
|---|---|
| Crons | Every cron except a declared allowlist of housekeeping crons, each allowlisted by external identifier with the reason it is safe |
| Mail | Through the mail capture; on 12.0–15.0 the mail server a queued mail's message names is cleared, since those versions send through it even when archived |
| Queued jobs | Held so that no job runner executes them |
| Tax and EDI | Odoo's Spanish EDI test environment (`l10n_es_edi_test_env`, 14.0–17.0), its SII and TicketBAI test environments (18.0–20.0) and VERI\*FACTU's (17.0–20.0); the OCA Spanish SII disabled and in test mode, for `l10n_es_aeat_sii` (12.0) and `l10n_es_aeat_sii_oca` (13.0 onwards); OCA VERI\*FACTU and TicketBAI in test mode; the EDI proxy out of production (its `edi_mode`, or on 14.0–16.0 its `account_edi_proxy_client.demo` parameter), the Malaysian and Greek EDI included; Peppol's mode in demo |
| Payment | Providers or acquirers out of production state (from 20.0 on, not live), and their credentials replaced: a point of sale's Stripe terminal uses the key whatever the state, and 12.0's Stripe has no test address |
| Point of sale | Card terminals in test mode or without their key, cash machines and Six terminals without their address; only in the payment methods that have one |
| Print on demand | Gelato's key replaced |
| Delivery | Carriers out of production environment |
| Accounts and calendars | OAuth providers disabled; Google and Microsoft calendar synchronisation stopped, in every table their tokens lived in from 12.0 to 20.0 |
| Webhooks | Webhook server actions disabled |
| IAP | Accounts disabled; a token longer than 33 characters replaced whole, as Odoo 17.0–20.0 do |
| Push, storage, secrets | Web push keys emptied and devices' endpoints pointed nowhere; cloud storage settings emptied; certificate, private key and Twilio passwords replaced |
| Identity | `web.base.url` pointed at the local instance and unfrozen; a new `database.uuid`; `database.is_neutralized` set |

#### Scenario: One catalogue across versions

- **WHEN** a 12.0 database, which has `payment_acquirer` and no `payment_provider`, is neutralised
- **THEN** the payment rule applies to `payment_acquirer`, and the rules for tables 12.0 does not have are
  reported as not applicable

#### Scenario: A live payment provider on 20.0

- **WHEN** a 20.0 database, whose `payment_provider` has `is_live` and no `state`, has a live provider and is
  neutralised
- **THEN** no provider is live, and a restore gives back the ones that were

#### Scenario: A Stripe terminal in a neutralised copy

- **WHEN** a cashier charges with a Stripe terminal in a neutralised copy
- **THEN** Odoo calls Stripe without production's key

#### Scenario: The OCA SII after the module was renamed

- **WHEN** a database migrated to 18.0, where the SII module is `l10n_es_aeat_sii_oca`, is neutralised
- **THEN** its companies' `sii_enabled` is false and `sii_test` true, as in 12.0 under `l10n_es_aeat_sii`

#### Scenario: Odoo's Spanish EDI on 14.0–17.0

- **WHEN** a 16.0 database whose companies have `l10n_es_edi_test_env` false is neutralised
- **THEN** it is true afterwards, recorded, and the check no longer reports it

#### Scenario: A company not yet registered in Peppol

- **WHEN** an 18.0 database with `account_peppol` has no `account_peppol.edi.mode` parameter, and is neutralised
- **THEN** Odoo reads its Peppol mode as `demo`, and a restore removes the parameter

#### Scenario: A rule whose label is not stored

- **WHEN** an 18.0 database has IAP accounts (whose `service_name` is not a stored column)
- **THEN** the IAP rule still applies, and the check names the rows by id

### Requirement: Production settings come back only when explicitly asked

The system SHALL offer an action that restores a neutralised database's recorded values. It SHALL run
**only when the operator chooses it and types its confirmation phrase**. No migration step, driver, seed,
workspace action or other flow SHALL call it.

It SHALL:
- put back exactly the recorded original values;
- restore the mail capture through the mail capture's own restore;
- remove its record once everything it names has been dealt with.

A recorded value whose table, column or row no longer exists, because a migration moved it, SHALL NOT be lost
with the record. The action SHALL keep it in a table of the database (`odwg_not_restored`) with production's
value, and SHALL name, after the restore, each table and column, its rows and what is gone. It SHALL NOT print
the values, which may be secrets.

What was recorded in `payment_acquirer` SHALL be put back in `payment_provider` where a migration renamed the table
(16.0), whose rows keep their ids.

A website's domain recorded before 15.0 SHALL be put back in a database of 15.0 or later with `https://` before it,
as OpenUpgrade does with the domains it finds. This is the only recorded value that changes.

A row that did not exist in production SHALL be left as neutralised and named, for the operator to decide.
This covers a cron created by a migration step, and any row first recorded after the source database's
first neutralisation.

Where no neutralisation is recorded, the action SHALL say so and change nothing.

#### Scenario: A migrated database opened for testing stays neutralised

- **WHEN** a migration chain finishes and the resulting database is opened on the development host
- **THEN** it is still neutralised, and nothing restored it

#### Scenario: The day of the cutover

- **WHEN** the operator restores the migrated database and types the phrase
- **THEN** the production crons are active again with the state they had, the tax integration is back in
  production mode, `web.base.url` and `database.uuid` are production's, mail flows through the client's
  own servers, and the crons the migration created are listed as left off

#### Scenario: The payment keys after 16.0

- **WHEN** a copy of 12.0 with a Stripe key is neutralised, migrated to 18.0 and restored
- **THEN** the provider has production's key again

#### Scenario: A setting the migration moved to another table

- **WHEN** the recorded column of a tax integration no longer exists in the migrated database
- **THEN** the other values are put back, the action warns that this one was not, and its production value can be
  read in `odwg_not_restored`

#### Scenario: Nothing recorded

- **WHEN** restore is run on a database that was never neutralised
- **THEN** it reports that no neutralisation is recorded and changes nothing
