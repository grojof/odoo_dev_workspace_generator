# Design

## A table of its own

- **Rejected: leaving those rows in the record.** The restore gives back the values of the first run. With an old
  record left, a later neutralisation would be the second run, and its restore would take production's values
  for rows production never had.
- **Rejected: printing the values.** Some are passwords and keys, and the output may be kept in a log.
