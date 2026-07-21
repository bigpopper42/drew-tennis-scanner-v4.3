"""Read-only Polymarket US market discovery.

Version 4.3 treats Polymarket as the source of truth for the set of tradable
live tennis matches. API Tennis is used later to enrich those matches.

This module deliberately uses gateway.polymarket.us. No wallet, account, or
trading credentials are required.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests

US_BASE = "https://gateway.polymarket.us"
DEFAULT_TIMEOUT = 20


class PolymarketUSError(RuntimeError):
    pass


@dataclass
class DiscoveryResult:
    """Result of a multi-source Polymarket tennis discovery pass."""

    matches: List[Dict[str, Any]] = field(default_factory=list)
    events: List[Dict[str, Any]] = field(default_factory=list)
    sources: Dict[str, int] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)


def _get(path: str, params: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    response = requests.get(
        f"{US_BASE}{path}",
        params=params or {},
        timeout=DEFAULT_TIMEOUT,
        headers={"Accept": "application/json", "User-Agent": "DrewTennisScanner/4.3"},
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise PolymarketUSError("Polymarket US returned an unexpected response format.")
    return payload


def normalize_name(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "").encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-zA-Z0-9 ]+", " ", value).lower()
    return " ".join(value.split())


def _safe_bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value or "").strip().lower()
    if text in {"true", "1", "yes", "live", "open", "active", "in_progress", "in progress"}:
        return True
    if text in {"false", "0", "no", "closed", "ended", "finished", "final"}:
        return False
    return None


def _event_haystack(event: Dict[str, Any]) -> str:
    participants = event.get("participants") or []
    participant_text = " ".join(
        str(p.get("name") or p.get("title") or p) if isinstance(p, dict) else str(p)
        for p in participants
    )
    series = event.get("series") or event.get("league") or {}
    series_text = (
        " ".join(str(series.get(key) or "") for key in ("title", "name", "slug"))
        if isinstance(series, dict)
        else str(series)
    )
    return normalize_name(
        " ".join(
            [
                str(event.get("title", "")),
                str(event.get("subtitle", "")),
                str(event.get("description", "")),
                str(event.get("slug", "")),
                str(event.get("category", "")),
                str(event.get("subcategory", "")),
                str(event.get("seriesSlug", "")),
                series_text,
                participant_text,
            ]
        )
    )


def _is_tennis_event(event: Dict[str, Any]) -> bool:
    sources = [str(source) for source in (event.get("_discovery_sources") or [])]
    if "sport:tennis" in sources:
        return True
    for source in sources:
        normalized_source = normalize_name(source)
        if source.startswith("league:") and any(token in normalized_source for token in ("atp", "wta", "tennis", "challenger", "itf")):
            return True

    haystack = _event_haystack(event)
    explicit = normalize_name(
        " ".join(
            [
                str(event.get("sport") or ""),
                str(event.get("category") or ""),
                str(event.get("subcategory") or ""),
                str(event.get("seriesSlug") or ""),
            ]
        )
    )
    if "tennis" in explicit:
        return True
    tennis_tokens = (" atp ", " wta ", " challenger ", " itf ", " grand slam ")
    padded = f" {haystack} "
    return any(token in padded for token in tennis_tokens)


def _event_is_live(event: Dict[str, Any]) -> bool:
    if _safe_bool(event.get("ended")) is True:
        return False
    if _safe_bool(event.get("closed")) is True:
        return False
    if _safe_bool(event.get("live")) is True:
        return True

    state = event.get("eventState") or {}
    if isinstance(state, dict):
        state_text = normalize_name(
            " ".join(str(state.get(key) or "") for key in ("status", "state", "phase", "period"))
        )
        if any(token in state_text for token in ("live", "in progress", "playing", "started")):
            return True
        if any(token in state_text for token in ("ended", "finished", "final", "canceled", "cancelled")):
            return False

    period = normalize_name(str(event.get("period") or ""))
    if period and period not in {"final", "ended", "finished", "scheduled", "pregame", "pre game"}:
        return True

    # Last-resort fallback for feeds that omit `live` but include a non-empty score.
    score = str(event.get("score") or "").strip()
    if score and score not in {"0-0", "0 - 0", "-"} and _safe_bool(event.get("active")) is not False:
        return True
    return False


def _event_key(event: Dict[str, Any]) -> Tuple[str, str]:
    event_id = str(event.get("id") or event.get("eventId") or "").strip()
    slug = str(event.get("slug") or event.get("ticker") or "").strip()
    if event_id or slug:
        return event_id, slug
    return normalize_name(str(event.get("title") or "")), str(event.get("startTime") or event.get("startDate") or "")


def _dedupe_events(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for event in events:
        if not isinstance(event, dict):
            continue
        key = _event_key(event)
        if key not in merged:
            merged[key] = dict(event)
            continue
        existing = merged[key]
        # Prefer the richer copy while preserving markets/participants from both.
        if len(str(event)) > len(str(existing)):
            primary, secondary = dict(event), existing
        else:
            primary, secondary = existing, event
        for collection_key in ("markets", "participants", "_discovery_sources"):
            combined: List[Any] = []
            seen = set()
            for item in list(primary.get(collection_key) or []) + list(secondary.get(collection_key) or []):
                marker = str(item.get("id") or item.get("slug") or item) if isinstance(item, dict) else str(item)
                if marker not in seen:
                    seen.add(marker)
                    combined.append(item)
            if combined:
                primary[collection_key] = combined
        merged[key] = primary
    return list(merged.values())


def _extract_participant_names(event: Dict[str, Any]) -> List[str]:
    names: List[str] = []
    for participant in event.get("participants") or []:
        if isinstance(participant, dict):
            name = participant.get("name") or participant.get("title") or participant.get("shortName")
            role = normalize_name(str(participant.get("role") or participant.get("type") or ""))
            if role and role not in {"player", "home", "away", "competitor", "participant", ""}:
                continue
        else:
            name = participant
        text = str(name or "").strip()
        if text and normalize_name(text) not in {normalize_name(existing) for existing in names}:
            names.append(text)

    if len(names) >= 2:
        return names[:2]

    # Some event payloads encode the two players only in the title/subtitle.
    for source in (event.get("title"), event.get("subtitle")):
        text = str(source or "").strip()
        for pattern in (r"\s+vs\.?\s+", r"\s+v\.?\s+", r"\s+@\s+"):
            parts = re.split(pattern, text, maxsplit=1, flags=re.IGNORECASE)
            if len(parts) == 2:
                left, right = (part.strip(" -:|") for part in parts)
                if left and right:
                    return [left, right]
    return names[:2]


def _market_text(market: Dict[str, Any]) -> str:
    outcomes = market.get("sides") or market.get("outcomes") or []
    outcome_text = " ".join(
        str(side.get("name") or side.get("title") or side.get("outcome") or side)
        if isinstance(side, dict)
        else str(side)
        for side in outcomes
    )
    return normalize_name(
        " ".join(
            [
                str(market.get("question") or ""),
                str(market.get("title") or ""),
                str(market.get("slug") or ""),
                str(market.get("marketType") or market.get("type") or ""),
                outcome_text,
            ]
        )
    )


def _match_winner_score(market: Dict[str, Any], players: Sequence[str]) -> int:
    text = _market_text(market)
    market_type = normalize_name(str(market.get("marketType") or market.get("type") or ""))
    score = 0
    if market_type in {"moneyline", "money line", "match winner", "winner", "win"}:
        score += 12
    if any(phrase in text for phrase in ("match winner", "to win match", "will win", "moneyline", "money line")):
        score += 10
    if "winner" in text or " win " in f" {text} ":
        score += 4

    normalized_players = [normalize_name(player) for player in players if player]
    surname_hits = 0
    full_hits = 0
    for player in normalized_players:
        if player and player in text:
            full_hits += 1
        surname = player.split()[-1] if player else ""
        if surname and surname in text:
            surname_hits += 1
    score += full_hits * 5 + surname_hits * 2

    # Exclude common non-moneyline tennis markets.
    exclusions = (
        "set winner",
        "game winner",
        "first set",
        "second set",
        "third set",
        "total games",
        "over ",
        "under ",
        "spread",
        "handicap",
        "exact score",
        "tiebreak",
        "tie break",
    )
    if any(term in text for term in exclusions):
        score -= 30
    return score


def _best_match_winner_market(event: Dict[str, Any], players: Sequence[str]) -> Tuple[Dict[str, Any], int]:
    markets = [market for market in (event.get("markets") or []) if isinstance(market, dict)]
    if not markets:
        return {}, 0
    ranked = sorted(((market, _match_winner_score(market, players)) for market in markets), key=lambda item: item[1], reverse=True)
    best_market, best_score = ranked[0]
    # A positive score is enough when the event itself clearly has two tennis players.
    if best_score > 0:
        return best_market, best_score
    return {}, best_score


def _build_match_row(event: Dict[str, Any]) -> Dict[str, Any]:
    players = _extract_participant_names(event)
    market, market_score = _best_match_winner_market(event, players)
    return {
        "event_id": event.get("id") or event.get("eventId"),
        "event_title": event.get("title") or event.get("subtitle"),
        "event_slug": event.get("slug"),
        "event_live": _event_is_live(event),
        "event_score": event.get("score"),
        "event_period": event.get("period"),
        "event_state": event.get("eventState"),
        "event_start": event.get("startTime") or event.get("startDate"),
        "game_id": event.get("gameId"),
        "sportradar_game_id": event.get("sportradarGameId"),
        "series_slug": event.get("seriesSlug") or (event.get("series") or {}).get("slug") if isinstance(event.get("series") or {}, dict) else event.get("seriesSlug"),
        "player1": players[0] if len(players) > 0 else "",
        "player2": players[1] if len(players) > 1 else "",
        "players_found": len(players) >= 2,
        "market_id": market.get("id"),
        "market_title": market.get("question") or market.get("title") or event.get("title"),
        "market_slug": market.get("slug") or event.get("slug"),
        "market_type": market.get("marketType") or market.get("type"),
        "match_winner_market": bool(market),
        "match_winner_score": market_score,
        "market_confidence": round(min(100.0, max(0.0, 45.0 + market_score * 2.0)), 1) if market else 0.0,
        "active": market.get("active", event.get("active")) if market else event.get("active"),
        "closed": market.get("closed", event.get("closed")) if market else event.get("closed"),
        "volume": market.get("volume", event.get("volume")) if market else event.get("volume"),
        "liquidity": market.get("liquidity", event.get("liquidity")) if market else event.get("liquidity"),
        "sides": market.get("sides") or market.get("outcomes") or [] if market else [],
        "raw_event": event,
        "raw_market": market,
    }


def _flatten_events(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Backward-compatible one-row-per-market flattening used by manual search."""
    rows: List[Dict[str, Any]] = []
    seen = set()
    for event in events:
        markets = event.get("markets") or []
        if not markets:
            markets = [{}]
        for market in markets:
            players = _extract_participant_names(event)
            row = _build_match_row({**event, "markets": [market]})
            row["player1"] = players[0] if len(players) > 0 else row.get("player1", "")
            row["player2"] = players[1] if len(players) > 1 else row.get("player2", "")
            key = (row.get("market_id"), row.get("market_slug"), row.get("market_title"))
            if key not in seen:
                seen.add(key)
                rows.append(row)
    return rows


def _paginate_events(
    path: str,
    params: Optional[Dict[str, Any]] = None,
    *,
    limit: int = 50,
    max_pages: int = 10,
) -> List[Dict[str, Any]]:
    events: List[Dict[str, Any]] = []
    base_params = dict(params or {})
    for page in range(max(1, max_pages)):
        offset = page * limit
        payload = _get(path, {**base_params, "limit": limit, "offset": offset})
        batch = payload.get("events") or []
        if not isinstance(batch, list) or not batch:
            break
        events.extend(event for event in batch if isinstance(event, dict))
        if len(batch) < limit:
            break
    return events


def search_us_markets(query: str, limit: int = 25, pages: int = 2) -> List[Dict[str, Any]]:
    query = (query or "").strip()
    if not query:
        return []
    events: List[Dict[str, Any]] = []
    for page in range(1, max(1, pages) + 1):
        payload = _get("/v1/search", {"query": query, "limit": limit, "page": page})
        batch = payload.get("events") or []
        if not isinstance(batch, list) or not batch:
            break
        events.extend(event for event in batch if isinstance(event, dict))
        if len(batch) < limit:
            break
    return _flatten_events(events)


def fetch_league_events(league: str, limit: int = 50, max_pages: int = 10) -> List[Dict[str, Any]]:
    """Fetch league events from the documented league endpoint."""
    normalized = str(league or "").strip().lower()
    if not normalized:
        return []
    events = _paginate_events(
        f"/v2/leagues/{normalized}/events",
        {"type": "sport", "section": "general"},
        limit=min(max(1, limit), 50),
        max_pages=max_pages,
    )
    return _flatten_events(events)


def fetch_atp_events(limit: int = 50) -> List[Dict[str, Any]]:
    return fetch_league_events("atp", limit=limit)


def fetch_wta_events(limit: int = 50) -> List[Dict[str, Any]]:
    return fetch_league_events("wta", limit=limit)


def fetch_all_leagues(limit: int = 50, max_pages: int = 10) -> List[Dict[str, Any]]:
    leagues: List[Dict[str, Any]] = []
    for page in range(max(1, max_pages)):
        offset = page * limit
        payload = _get("/v2/leagues", {"limit": min(limit, 50), "offset": offset})
        batch = payload.get("leagues") or []
        if not isinstance(batch, list) or not batch:
            break
        leagues.extend(row for row in batch if isinstance(row, dict))
        if len(batch) < limit:
            break
    return leagues


def _tennis_league_slugs(leagues: Iterable[Dict[str, Any]]) -> List[str]:
    slugs: List[str] = []
    for league in leagues:
        text = normalize_name(" ".join([str(league.get("name") or ""), str(league.get("slug") or "")]))
        padded = f" {text} "
        if any(token in padded for token in (" atp ", " wta ", " tennis ", " challenger ", " itf ")):
            slug = str(league.get("slug") or "").strip()
            if slug and slug not in slugs:
                slugs.append(slug)
    return slugs


def discover_live_tennis_matches(limit: int = 50, max_pages: int = 10) -> DiscoveryResult:
    """Discover all live tennis events using multiple documented endpoints.

    The sport-wide endpoint is primary. League, general live-event, and search
    endpoints are merged as coverage fallbacks. Every source is deduplicated by
    stable event ID/slug before filtering to live tennis events.
    """

    result = DiscoveryResult()
    collected: List[Dict[str, Any]] = []

    def collect(source: str, loader: Any) -> None:
        try:
            batch = loader()
            events = batch if isinstance(batch, list) else []
            result.sources[source] = len(events)
            for event in events:
                if not isinstance(event, dict):
                    continue
                tagged = dict(event)
                tagged["_discovery_sources"] = list(dict.fromkeys(list(tagged.get("_discovery_sources") or []) + [source]))
                collected.append(tagged)
        except (requests.RequestException, PolymarketUSError, ValueError, TypeError) as exc:
            result.sources[source] = 0
            result.errors.append(f"{source}: {exc}")

    collect(
        "sport:tennis",
        lambda: _paginate_events(
            "/v2/sports/tennis/events",
            {"type": "sport", "section": "general"},
            limit=min(max(1, limit), 50),
            max_pages=max_pages,
        ),
    )

    # The generic Events API is a useful fallback if the sport endpoint omits a
    # league or temporarily returns a partial page.
    collect(
        "events:live-sports",
        lambda: _paginate_events(
            "/v1/events",
            {"active": "true", "closed": "false", "live": "true", "categories": "sports"},
            limit=min(max(1, limit), 100),
            max_pages=max_pages,
        ),
    )

    try:
        leagues = fetch_all_leagues(limit=50, max_pages=max_pages)
        result.sources["leagues:index"] = len(leagues)
        for slug in _tennis_league_slugs(leagues):
            collect(
                f"league:{slug}",
                lambda slug=slug: _paginate_events(
                    f"/v2/leagues/{slug}/events",
                    {"type": "sport", "section": "general"},
                    limit=min(max(1, limit), 50),
                    max_pages=max_pages,
                ),
            )
    except (requests.RequestException, PolymarketUSError, ValueError, TypeError) as exc:
        result.sources["leagues:index"] = 0
        result.errors.append(f"leagues:index: {exc}")

    # Search is a final recall fallback. It is not the primary discovery path.
    try:
        search_rows = search_us_markets("tennis", limit=min(max(1, limit), 50), pages=min(max_pages, 5))
        search_events = [row.get("raw_event") for row in search_rows if isinstance(row.get("raw_event"), dict)]
        result.sources["search:tennis"] = len(search_events)
        for event in search_events:
            tagged = dict(event)
            tagged["_discovery_sources"] = list(dict.fromkeys(list(tagged.get("_discovery_sources") or []) + ["search:tennis"]))
            collected.append(tagged)
    except (requests.RequestException, PolymarketUSError, ValueError, TypeError) as exc:
        result.sources["search:tennis"] = 0
        result.errors.append(f"search:tennis: {exc}")

    deduped = _dedupe_events(collected)
    live_tennis = [event for event in deduped if _is_tennis_event(event) and _event_is_live(event)]
    result.events = live_tennis
    result.matches = [_build_match_row(event) for event in live_tennis]
    result.matches.sort(key=lambda row: (str(row.get("event_start") or ""), str(row.get("event_title") or "")))
    return result


def match_tennis_market(
    player1: str,
    player2: str,
    league: Optional[str] = None,
    competition_group: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Find likely tennis markets for the legacy API-first live-match page."""
    p1, p2 = normalize_name(player1), normalize_name(player2)
    surnames = [x.split()[-1] for x in (p1, p2) if x]
    queries = [f"{player1} {player2}", player1, player2]
    candidates: List[Dict[str, Any]] = []
    seen = set()

    for query in queries:
        try:
            rows = search_us_markets(query, limit=25, pages=2)
        except (requests.RequestException, PolymarketUSError):
            rows = []
        for row in rows:
            key = (row.get("market_id"), row.get("market_slug"), row.get("market_title"))
            if key not in seen:
                seen.add(key)
                candidates.append(row)

    def relevance(row: Dict[str, Any]) -> int:
        text = normalize_name(
            " ".join(
                [
                    str(row.get("event_title", "")),
                    str(row.get("market_title", "")),
                    str(row.get("event_slug", "")),
                    str(row.get("market_slug", "")),
                ]
            )
        )
        full_hits = sum(1 for p in (p1, p2) if p and p in text)
        surname_hits = sum(1 for surname in surnames if surname and surname in text)
        both_surnames = len(surnames) == 2 and all(surname in text for surname in surnames)
        return full_hits * 10 + surname_hits * 4 + (8 if both_surnames else 0) + (2 if row.get("event_live") else 0)

    ranked = sorted((row for row in candidates if relevance(row) > 0), key=relevance, reverse=True)
    if ranked and relevance(ranked[0]) >= 8:
        return ranked

    normalized_league = str(league or "").strip().upper()
    normalized_group = str(competition_group or "").strip().upper()
    fallback: List[Dict[str, Any]] = []
    if normalized_league in {"ATP", "WTA"} and normalized_group != "ITF":
        try:
            fallback = fetch_league_events(normalized_league)
        except (requests.RequestException, PolymarketUSError):
            fallback = []

    for row in fallback:
        text = normalize_name(
            " ".join(
                [
                    str(row.get("event_title", "")),
                    str(row.get("market_title", "")),
                    str(row.get("event_slug", "")),
                    str(row.get("market_slug", "")),
                ]
            )
        )
        if surnames and all(surname in text for surname in surnames):
            key = (row.get("market_id"), row.get("market_slug"), row.get("market_title"))
            if key not in seen:
                seen.add(key)
                candidates.append(row)

    return sorted((row for row in candidates if relevance(row) > 0), key=relevance, reverse=True)


def get_bbo(market_slug: str) -> Dict[str, Any]:
    if not market_slug:
        return {}
    try:
        return _get(f"/v1/markets/{market_slug}/bbo")
    except (requests.RequestException, PolymarketUSError):
        return {}


def extract_display_price(row: Dict[str, Any]) -> Optional[float]:
    """Best-effort extraction of a price in cents from market side data."""
    market = row.get("raw_market") or {}
    for key in ("price", "lastPrice", "lastTradePrice", "yesPrice", "outcomePrice"):
        value = market.get(key)
        try:
            number = float(value)
            return round(number * 100 if number <= 1 else number, 2)
        except (TypeError, ValueError):
            pass
    sides = row.get("sides") or []
    if isinstance(sides, list):
        for side in sides:
            if not isinstance(side, dict):
                continue
            label = str(side.get("name") or side.get("title") or side.get("outcome") or "").lower()
            if label in {"yes", "home", "away"} or not label:
                for key in ("price", "lastPrice", "lastTradePrice"):
                    try:
                        number = float(side.get(key))
                        return round(number * 100 if number <= 1 else number, 2)
                    except (TypeError, ValueError):
                        pass
    return None


def extract_bbo_prices(payload: Dict[str, Any]) -> Dict[str, Optional[float]]:
    """Return long/YES and short/NO executable estimates in cents."""
    data = payload.get("marketData") if isinstance(payload, dict) else None
    data = data if isinstance(data, dict) else {}

    def amount(name: str) -> Optional[float]:
        raw = data.get(name)
        if isinstance(raw, dict):
            raw = raw.get("value")
        try:
            number = float(raw)
            return round(number * 100 if number <= 1 else number, 2)
        except (TypeError, ValueError):
            return None

    best_ask = amount("bestAsk")
    best_bid = amount("bestBid")
    current = amount("currentPx")
    last = amount("lastTradePx")
    return {
        "long_buy_cents": best_ask,
        "short_buy_cents": round(100 - best_bid, 2) if best_bid is not None else None,
        "best_bid_cents": best_bid,
        "best_ask_cents": best_ask,
        "current_cents": current,
        "last_trade_cents": last,
    }
