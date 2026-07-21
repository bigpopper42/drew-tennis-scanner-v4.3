# Version 4.3 Build Notes

## Objective

Fix Version 4.2's incomplete live-market coverage before building the Railway worker.

## Architecture change

Old flow:

```text
API Tennis → supported live matches → search Polymarket one match at a time
```

New flow:

```text
Polymarket live tennis → deduplicate events → identify match-winner market → reconcile API Tennis → classify data tier
```

## New files

- `scanner/reconciliation.py`
- `tests/test_reconciliation.py`
- `tests/test_polymarket.py`

## Major changes

- added sport-wide Polymarket tennis discovery
- added offset pagination
- added generic live-sports and league fallbacks
- added search fallback
- added stable event deduplication
- added participant extraction
- added match-winner market detection
- added accents, initials, reversed-order, time, and tournament matching
- added ambiguity protection
- added persistent confirmed aliases
- added FULL_STATS, PARTIAL_STATS, SCORE_ONLY, and UNMATCHED tiers
- added match, data, and market confidence values
- added Coverage Monitor tab
- restricted Coverage Monitor scanner loading to FULL_STATS
- preserved Version 4.2 manual and API-first workflows

## Validation performed

- Python compilation passed
- 12 unit tests passed
- Streamlit AppTest initial render passed with zero exceptions
- Streamlit health endpoint returned `ok`
- Version 4.2 seven-event API Tennis sample was processed:
  - 7 total events
  - 5 supported singles events
  - all 5 classified FULL_STATS
  - synthetic Polymarket reconciliation matched all 5, including reversed order

## Not validated in the build environment

The environment could not resolve the public Polymarket or API Tennis hostnames, so a real live external coverage scan was not possible during packaging. The deployed Streamlit app is the required live integration test.
