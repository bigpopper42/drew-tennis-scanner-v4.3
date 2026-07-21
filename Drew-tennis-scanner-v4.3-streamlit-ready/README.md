# Tennis Scanner Assistant — Version 4.3

Version 4.3 fixes the largest coverage problem in Version 4.2: the scanner no longer begins with the smaller API Tennis live-match list and then searches Polymarket one match at a time.

The new coverage flow is:

```text
Polymarket US live tennis events
        ↓
Complete tradable-match list
        ↓
Conservative API Tennis reconciliation
        ↓
Data-quality classification
        ↓
FULL_STATS matches may enter the existing decision engine
```

The app remains read-only and paper-trading only. It does not place orders or access a Polymarket account.

## What is new

### Polymarket-first discovery

The Coverage Monitor combines and deduplicates live tennis events from documented Polymarket US endpoints:

- sport-wide tennis events
- generic live sports events
- tennis-related league events
- tennis search as a final fallback

Pagination is supported. Events are deduplicated by stable event ID and slug.

### Conservative API Tennis matching

Each Polymarket match is compared with supported API Tennis live singles events using:

- both player names
- reversed player order
- accent removal
- initial-to-full-name matching
- start-time proximity
- tournament similarity
- persistent, manually confirmed player aliases
- ambiguity protection when two candidates are too close

A weak or ambiguous match remains visible as `UNMATCHED` or `AMBIGUOUS`. It is not silently attached.

### Data-quality tiers

Every Polymarket match is classified as:

- `FULL_STATS`: score, server, current game, point-by-point data, and required service statistics for both players
- `PARTIAL_STATS`: matched event with some useful live data missing
- `SCORE_ONLY`: reliable score but no detailed statistical support
- `UNMATCHED`: no safe API Tennis match

Only `FULL_STATS` matches can be loaded from the Coverage Monitor into the existing trade decision engine.

### Three separate confidence measurements

- **Match confidence:** confidence that the Polymarket event and API Tennis event are the same match
- **Data confidence:** completeness of the live API Tennis statistics
- **Market confidence:** confidence that the selected Polymarket market is a match-winner market rather than a set, game, spread, or total market

These are not win probabilities and do not replace the Stability Score.

## Supported API Tennis categories

- ATP Singles
- WTA Singles
- Challenger Men Singles
- Challenger Women Singles
- ITF Men Singles
- ITF Women Singles

Excluded:

- doubles
- juniors
- exhibitions
- unsupported formats

## Streamlit tabs

### Scan a match

The existing Version 4.2 manual decision engine, hard rules, Stability Score, and paper-log workflow are preserved.

### Trade log

Stores manual paper recommendations in SQLite. Download the CSV regularly because Streamlit Community Cloud local storage can reset.

### Coverage monitor

Use this as the primary live workflow:

1. Press **Scan all live Polymarket tennis matches**.
2. Compare the live Polymarket count with the Polymarket app.
3. Review matched, ambiguous, and unmatched events.
4. Filter by data tier.
5. Inspect a match and its raw provider payloads.
6. Load only a `FULL_STATS` match into the scanner.
7. Confirm the backed market side before attaching the price.

### Live API feed

The legacy API-first page remains available for debugging and direct API Tennis inspection. It is no longer the preferred way to measure Polymarket market coverage.

### Polymarket US

Manual public search remains available for diagnostics.

### Diagnostics

Shows cached data and local component status.

## Confirmed player aliases

The Coverage Monitor includes a manual alias form. Use it only after verifying that two names refer to the same player.

Aliases are stored in:

```text
data/player_aliases.json
```

Example:

```json
{
  "a zverev": "alexander zverev"
}
```

Streamlit local storage is not permanent. The Railway/Supabase version will move aliases into the hosted database.

## Streamlit secret

In Streamlit Community Cloud, open **Manage app → Settings → Secrets** and add:

```toml
API_TENNIS_KEY = "your-key-here"
```

Never commit the real key to GitHub.

## Deployment

1. Extract the Version 4.3 ZIP.
2. Open the extracted folder.
3. Upload the files and folders inside it to the root of the existing GitHub repository.
4. Replace matching Version 4.2 files.
5. Commit the update.
6. Confirm Streamlit still points to:

```text
streamlit_app.py
```

7. Wait for Streamlit to redeploy.
8. Open **Coverage monitor**.
9. Run the live coverage scan.
10. Record these counts:
   - live Polymarket matches
   - matched to API Tennis
   - FULL_STATS
   - PARTIAL_STATS
   - SCORE_ONLY
   - UNMATCHED / AMBIGUOUS

Do not start Railway until the live Polymarket count is close to the count visible in the Polymarket app and the match reconciliation has been manually checked.

## Local testing

```bash
python -m unittest discover -s tests -v
streamlit run streamlit_app.py
```

## Tests included

The repository includes tests for:

- accents
- initials
- reversed player order
- same-surname false matches
- ambiguous duplicate candidates
- tournament tie-breaking
- missing-stat data tiers
- pagination
- duplicate Polymarket events
- exclusion of total-games markets from match-winner selection

## Current limitations

- Live external endpoints could not be called during the package build, so the exact current Polymarket payload must be verified after deployment.
- API Tennis may genuinely lack detailed data for some Polymarket matches.
- `PARTIAL_STATS`, `SCORE_ONLY`, `UNMATCHED`, and `AMBIGUOUS` are coverage records, not trade signals.
- The SQLite paper log and local alias file are not persistent enough for Railway automation.
- Version 4.3 does not scan continuously in the background.

## Next gate

After Version 4.3 proves that it sees nearly all live Polymarket tennis matches and safely classifies API Tennis coverage, the next repository will add:

- Railway background worker
- Supabase persistence
- automatic scan snapshots
- duplicate-safe paper signals
- automatic result resolution

Telegram alerts and real order placement remain later stages.
