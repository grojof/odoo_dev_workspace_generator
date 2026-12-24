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
| Payment | Providers or acquirers out of production state (from 20.0 on, not live) |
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

### Requirement: Whether a copy can act on the outside is answerable without changing it

The system SHALL offer a read-only check that reports, for a chosen database, everything in it that can
still act on the outside:
- active crons outside the allowlist;
- queued jobs a runner would execute;
- tax, EDI, payment and delivery integrations in production mode;
- enabled OAuth providers and calendar synchronisation;
- enabled webhooks;
- enabled IAP accounts;
- whether mail can leave;
- a `web.base.url` that is not local.

It SHALL also report, as something that can act, a database of a version newer than the last one the catalogue was
read against: a rule whose column has another name there is skipped, so finding nothing proves nothing.

It SHALL state a verdict. It SHALL issue no statement that writes. It SHALL be available as
`odoo-dwg neutralise check --database X`, exiting zero when nothing can act, non-zero when something can,
and 2 when it could not tell.

#### Scenario: A fresh copy of production

- **WHEN** the check is run on a restored production dump that was never neutralised
- **THEN** it lists what can act, exits non-zero, and names the menu action that neutralises it

#### Scenario: A version nobody has read yet

- **WHEN** the check is run on a neutralised database of 21.0, or of Odoo Online's `saas~20.2`
- **THEN** it names `version-not-in-catalogue` and exits non-zero

#### Scenario: A neutralised copy

- **WHEN** the check is run on a neutralised database
- **THEN** it says nothing can act and exits zero
