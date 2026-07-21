# Automation Roadmap

## Current: Version 4.3

Polymarket-first coverage and conservative API Tennis reconciliation.

Required live validation before Railway:

- Polymarket count is close to the count visible in the Polymarket app
- no systematic missing ATP/WTA/Challenger/ITF group
- ambiguous and unmatched events have understandable reasons
- FULL_STATS mappings are manually checked for player order, score, server, and market side

## Next: Version 5 shadow worker

- `worker.py`
- Railway always-on process
- Polymarket-first scan loop
- API Tennis enrichment
- Supabase database
- scan snapshots
- first-signal deduplication
- paper trade records
- match result resolution
- worker heartbeat

No real trading.

## Later

- Telegram manual-trade alerts after enough validated paper signals
- analytics by league, competition group, price, serving state, and data tier
- authenticated order execution only after a large, profitable, error-free validation sample
