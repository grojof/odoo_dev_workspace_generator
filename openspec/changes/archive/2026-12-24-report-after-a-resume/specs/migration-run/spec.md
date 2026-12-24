## MODIFIED Requirements

### Requirement: The run records what it did, step by step

The driver SHALL append one line per event to a step log in the environment's logs directory: when it
happened, which run it belongs to, which step, what happened — started, succeeded, failed, was skipped as
already checkpointed, or restored — and, for a failure, the code the step exited with or, when it was not Odoo
that failed, what did.

**Every way out other than success SHALL be recorded**: a hook, a repair or a checkpoint that fails, a command that
stops the script, and an interruption by the operator. It SHALL be recorded on the step that was running, or on
none when there was none.

It SHALL be **appended and never rewritten**, so a run interrupted mid-step still leaves a readable record,
and SHALL accumulate across runs: the file is the history of every attempt on that chain.

A failure's recorded code SHALL be the step's own. Reading it from inside a negated test yields the status of
*not having failed*, which is zero, and every failure was recorded as a success.

Each line's timestamp SHALL be in a form the system journal's time filters accept, so a step's window can be
handed to the outbound firewall's journal rather than guessed at — that is how an operator finds out what a
step reached for while it ran.

#### Scenario: A failed step is recorded with the code it failed with

- **WHEN** a step exits non-zero
- **THEN** the step log holds its start and then its failure with that exit code, and no run-completed event

#### Scenario: A hook that fails

- **WHEN** a step's hook fails
- **THEN** the step log holds the step's failure, with the hook as its reason

#### Scenario: The operator stops the run

- **WHEN** the operator presses Ctrl-C while a step is running
- **THEN** the step log holds that step's failure

#### Scenario: An interrupted run still leaves a record

- **WHEN** a run is killed with no chance to write, while a step is running
- **THEN** the step log holds every event up to that step's start

#### Scenario: A step's window can be asked of the journal

- **WHEN** an operator has a step's start and end from the step log
- **THEN** they are accepted by the journal's time filters as they are written

### Requirement: A run can be followed while it happens

The driver is started by hand and may take hours. The system SHALL offer an action that follows a run from
what the driver writes as it goes, and that only **reads**: where the chain is, what the running step is
saying, and what it has reached for outside its own machine since that step began.

It SHALL show every step of the chain, including those the run has not reached — what has not happened yet
is part of knowing where a chain is — with each step's state and how long it took, or has been taking. It SHALL
also show the client-modules stage once it runs. A run that resumes another SHALL be followed as itself: the
earlier failure is not its outcome.

Stopping the watch SHALL NOT touch the run: the driver is another process, and the action SHALL say so on
leaving. It SHALL return to the migration menu rather than abandoning the section, since stopping a watch is
not abandoning the migration.

When the run ends, the action SHALL say how it ended and SHALL point at the report, because the live view
follows the *running* step and its last frame therefore holds no step detail.

Where nothing has been recorded yet, it SHALL say so rather than present an empty chain as an idle one.

#### Scenario: A chain in progress

- **WHEN** a run is on its third step of seven
- **THEN** the first two are shown with the time they took, the third as running with its elapsed time, and
  the remaining four as pending

#### Scenario: Stopping the watch leaves the run alone

- **WHEN** the operator interrupts the watch
- **THEN** it says the driver is unaffected and returns to the migration menu

#### Scenario: The run ends while being watched

- **WHEN** the run records its outcome
- **THEN** the watch reports it and names the report as where the detail is

### Requirement: The runs can be reported on, and what is open is named first

The system SHALL offer an action that reads back what the runs left — the driver's step log, each step's
Odoo log, and the outbound firewall's journal — and writes a report into the environment.

The report SHALL open with **what is still unresolved**, which is what it exists for: a step that failed, a
step that never finished, a step of the chain that never ran, and a step that *passed while its log holds an
error*, since a step succeeding and a step's log being clean are not the same thing. A report with nothing
recorded SHALL say so rather than read as a clean one.

A step's log SHALL be summarised by what its lines carry — level, logger, message and how many times it
occurred — and SHALL NOT be classified by meaning: what an OpenUpgrade step warns about is not something
this project asserts without evidence. Repeated lines SHALL be counted rather than repeated, because one
broken field can emit the same warning per record and ten thousand copies of it hide everything else.

The firewall's answers SHALL be asked for by **the step's own window**, from the step log, and SHALL be
limited to the step's own process, so the report says what the migration reached for rather than what the
host did while it ran. Refusals SHALL come first: on a host with the outbound firewall, Odoo is rejected
anywhere but localhost, so a refusal is the half worth reading. Where the journal cannot be read the report
SHALL say the answers were unavailable rather than imply there were none.

A step reported as skipped SHALL be shown as having run nothing that time. Its log and its reach SHALL be those of
the run that carried it out, named by its times, and an error in that log SHALL be open like any other. Where that
run is not recorded, the report SHALL say so.

#### Scenario: What is open comes before what happened

- **WHEN** a run's last step failed
- **THEN** the report names it under "still open" before the per-run detail

#### Scenario: A step that passed with errors in its log

- **WHEN** a step exits zero and its log holds an ERROR line
- **THEN** the report names it as open, with the first such message

#### Scenario: A resumed run

- **WHEN** a step ended well with an error in its log, the next one failed, and a second run resumed from there and ended
- **THEN** the report names the first step's error as open, though the second run skipped it

#### Scenario: A step's reach is asked for by its own window

- **WHEN** a step ran between two recorded instants
- **THEN** the firewall's journal is asked for exactly that window, and only that step's process
