## ADDED Requirements

### Requirement: A company's contacts are shared before the 15.0 step

For a chain that crosses 15.0, after the step's pre hook and before OpenUpgrade, the driver SHALL give to no company
the contacts of a company, and the addresses of its warehouses, that belong to another company, when the database has
Inventory. It SHALL list each one, with the company it belonged to and what it is the contact of, in
`logs/15.0-company-contacts.tsv`. It SHALL NOT change any other contact.

#### Scenario: A 12.0 database with two companies

- **WHEN** the second company was created by a user of the first, so its contact belongs to the first
- **THEN** the 15.0 step ends, that contact belongs to no company, and it is in the list
