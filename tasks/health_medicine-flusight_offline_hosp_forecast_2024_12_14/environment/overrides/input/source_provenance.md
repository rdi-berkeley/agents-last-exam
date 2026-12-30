# Source provenance

This bundle was constructed from public CDC FluSight / NHSN data files:

- Archived FluSight `time-series.csv` snapshot filtered to `as_of = 2024-12-14` for the historical input.
- Finalized values from public CDC FluSight / NHSN data for the hidden future target weeks.
- FluSight `locations.csv` for valid location codes and populations.

The public task bundle intentionally ships only the frozen local snapshot needed for offline evaluation.
