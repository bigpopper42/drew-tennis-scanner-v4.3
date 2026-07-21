from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

ALLOWED_GAME_SCORES = {
    "0-0", "15-0", "30-0", "40-0", "0-15", "15-15", "30-15", "40-15",
    "0-30", "15-30", "30-30", "40-30", "0-40", "15-40", "30-40",
    "Deuce", "Ad-In", "Ad-Out",
}

SUPPORTED_EVENT_TYPES = {
    "atp singles",
    "wta singles",
    "challenger men singles",
    "challenger women singles",
    "itf men singles",
    "itf women singles",
}

COMPETITION_GROUPS = {
    "atp singles": "Tour",
    "wta singles": "Tour",
    "challenger men singles": "Challenger",
    "challenger women singles": "Challenger",
    "itf men singles": "ITF",
    "itf women singles": "ITF",
}
GRAND_SLAM_NAMES = {
    "australian open",
    "roland garros",
    "french open",
    "wimbledon",
    "us open",
    "u.s. open",
}


@dataclass
class LiveMappingResult:
    updates: Dict[str, Any]
    api_fields: List[str]
    calculated_fields: List[str]
    manual_fields: List[str]
    warnings: List[str]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "updates": self.updates,
            "api_fields": self.api_fields,
            "calculated_fields": self.calculated_fields,
            "manual_fields": self.manual_fields,
            "warnings": self.warnings,
        }


def normalized_event_type(event: Mapping[str, Any]) -> str:
    return str(event.get("event_type_type") or "").strip().lower()


def event_league(event: Mapping[str, Any]) -> str:
    event_type = normalized_event_type(event)
    if event_type in {"atp singles", "challenger men singles", "itf men singles"}:
        return "ATP"
    if event_type in {"wta singles", "challenger women singles", "itf women singles"}:
        return "WTA"
    return "Unknown"


def event_competition_group(event: Mapping[str, Any]) -> str:
    return COMPETITION_GROUPS.get(normalized_event_type(event), "Unsupported")


def is_supported_singles(event: Mapping[str, Any]) -> bool:
    return normalized_event_type(event) in SUPPORTED_EVENT_TYPES


def filter_supported_singles_events(
    events: Iterable[Dict[str, Any]],
    enabled_groups: Optional[Iterable[str]] = None,
) -> List[Dict[str, Any]]:
    allowed_groups = set(enabled_groups) if enabled_groups is not None else {"Tour", "Challenger", "ITF"}
    return [
        event
        for event in events
        if is_supported_singles(event) and event_competition_group(event) in allowed_groups
    ]


# Backward-compatible aliases for older imports.
def is_supported_atp_singles(event: Mapping[str, Any]) -> bool:
    return is_supported_singles(event)


def filter_supported_atp_events(events: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return filter_supported_singles_events(events)


def _player_side(event: Mapping[str, Any], backed_player: str) -> Tuple[str, Any, str, Any]:
    first_name = str(event.get("event_first_player") or "Unknown")
    second_name = str(event.get("event_second_player") or "Unknown")
    if backed_player == first_name:
        return "First Player", event.get("first_player_key"), second_name, event.get("second_player_key")
    if backed_player == second_name:
        return "Second Player", event.get("second_player_key"), first_name, event.get("first_player_key")
    raise ValueError("The selected player does not match either player in the live event.")


def _other_side(side: str) -> str:
    return "Second Player" if side == "First Player" else "First Player"


def _parse_set_number(event: Mapping[str, Any]) -> int:
    status = str(event.get("event_status") or "")
    match = re.search(r"set\s*(\d+)", status, flags=re.IGNORECASE)
    if match:
        return int(match.group(1))

    score_numbers = []
    for item in event.get("scores") or []:
        try:
            score_numbers.append(int(item.get("score_set")))
        except (TypeError, ValueError):
            continue
    return max(score_numbers, default=1)


def _integer_games(value: Any) -> int:
    text = str(value or "0").strip()
    match = re.match(r"-?\d+", text)
    return max(0, int(match.group(0))) if match else 0


def _score_for_set(event: Mapping[str, Any], set_number: int) -> Tuple[int, int]:
    for item in event.get("scores") or []:
        try:
            number = int(item.get("score_set"))
        except (TypeError, ValueError):
            continue
        if number == set_number:
            return _integer_games(item.get("score_first")), _integer_games(item.get("score_second"))
    return 0, 0


def _perspective_pair(first: int, second: int, side: str) -> Tuple[int, int]:
    return (first, second) if side == "First Player" else (second, first)


def _normalize_point_token(value: str) -> str:
    token = value.strip().upper()
    if token in {"A", "AD", "ADV", "ADVANTAGE"}:
        return "A"
    if token in {"LOVE", "00"}:
        return "0"
    return token


def normalize_game_score(raw_score: Any, side: str, tiebreak: bool) -> str:
    if tiebreak:
        return "0-0"

    text = str(raw_score or "0 - 0").strip().replace("–", "-")
    parts = [part.strip() for part in text.split("-")]
    if len(parts) != 2:
        return "0-0"

    first, second = _normalize_point_token(parts[0]), _normalize_point_token(parts[1])
    backed, opponent = (first, second) if side == "First Player" else (second, first)

    if backed == "40" and opponent == "40":
        return "Deuce"
    if backed == "A":
        return "Ad-In"
    if opponent == "A":
        return "Ad-Out"

    normalized = f"{backed}-{opponent}"
    return normalized if normalized in ALLOWED_GAME_SCORES else "0-0"


def _current_set_entries(event: Mapping[str, Any], set_number: int) -> List[Mapping[str, Any]]:
    prefix = f"set {set_number}"
    return [
        item
        for item in (event.get("pointbypoint") or [])
        if str(item.get("set_number") or "").strip().lower().startswith(prefix)
    ]


def _is_tiebreak(event: Mapping[str, Any], set_number: int) -> bool:
    entries = _current_set_entries(event, set_number)
    if entries and "tiebreak" in str(entries[-1].get("set_number") or "").lower():
        return True
    first_games, second_games = _score_for_set(event, set_number)
    raw_game = str(event.get("event_game_result") or "")
    return first_games == 6 and second_games == 6 and bool(re.fullmatch(r"\s*\d+\s*-\s*\d+\s*", raw_game))


def _completed_games(event: Mapping[str, Any]) -> List[Mapping[str, Any]]:
    return [
        item
        for item in (event.get("pointbypoint") or [])
        if item.get("serve_winner") in {"First Player", "Second Player"}
        and "tiebreak" not in str(item.get("set_number") or "").lower()
    ]


def _set_number_from_entry(item: Mapping[str, Any]) -> Optional[int]:
    match = re.search(r"set\s*(\d+)", str(item.get("set_number") or ""), flags=re.IGNORECASE)
    return int(match.group(1)) if match else None


def _breaks_suffered_by_set(event: Mapping[str, Any], side: str, completed_sets: int) -> List[int]:
    counts = {number: 0 for number in range(1, completed_sets + 1)}
    opponent = _other_side(side)
    for game in _completed_games(event):
        number = _set_number_from_entry(game)
        if number not in counts:
            continue
        if game.get("player_served") == side and game.get("serve_winner") == opponent:
            counts[number] += 1
    return [counts[number] for number in range(1, completed_sets + 1)]


def _total_breaks_suffered(event: Mapping[str, Any], side: str) -> int:
    opponent = _other_side(side)
    return sum(
        1
        for game in _completed_games(event)
        if game.get("player_served") == side and game.get("serve_winner") == opponent
    )


def _current_break_lead(event: Mapping[str, Any], side: str, set_number: int, tiebreak: bool) -> int:
    if tiebreak:
        return 0
    opponent = _other_side(side)
    breaks_made = 0
    breaks_lost = 0
    for game in _completed_games(event):
        if _set_number_from_entry(game) != set_number:
            continue
        if game.get("player_served") == opponent and game.get("serve_winner") == side:
            breaks_made += 1
        elif game.get("player_served") == side and game.get("serve_winner") == opponent:
            breaks_lost += 1
    return max(0, breaks_made - breaks_lost)


def _stat_record(event: Mapping[str, Any], player_key: Any, name: str) -> Optional[Mapping[str, Any]]:
    key_text = str(player_key)
    for stat in event.get("statistics") or []:
        if str(stat.get("player_key")) != key_text:
            continue
        if str(stat.get("stat_period") or "").lower() != "match":
            continue
        if str(stat.get("stat_name") or "").strip().lower() == name.strip().lower():
            return stat
    return None


def _number_from_stat(stat: Optional[Mapping[str, Any]]) -> Optional[float]:
    if not stat:
        return None
    text = str(stat.get("stat_value") or "").strip().replace("%", "")
    try:
        return float(text)
    except ValueError:
        return None


def _break_points_faced(event: Mapping[str, Any], side: str, player_key: Any) -> int:
    saved = _stat_record(event, player_key, "Break Points Saved")
    if saved and saved.get("stat_total") is not None:
        try:
            return int(saved.get("stat_total"))
        except (TypeError, ValueError):
            pass

    count = 0
    for game in _completed_games(event):
        if game.get("player_served") != side:
            continue
        for point in game.get("points") or []:
            if point.get("break_point") is not None:
                count += 1
    return count


def _service_games_played(event: Mapping[str, Any], side: str) -> int:
    return sum(1 for game in _completed_games(event) if game.get("player_served") == side)


def _comfortable_holds_pct(event: Mapping[str, Any], side: str) -> Optional[float]:
    service_games = [game for game in _completed_games(event) if game.get("player_served") == side]
    if not service_games:
        return None

    comfortable = 0
    for game in service_games:
        held = game.get("serve_winner") == side
        faced_break_point = any(point.get("break_point") is not None for point in (game.get("points") or []))
        if held and not faced_break_point:
            comfortable += 1
    return round(comfortable / len(service_games) * 100, 1)


def _double_fault_rate(event: Mapping[str, Any], side: str, player_key: Any) -> Optional[float]:
    double_faults = _number_from_stat(_stat_record(event, player_key, "Double Faults"))
    service_games = _service_games_played(event, side)
    if double_faults is None or service_games <= 0:
        return None
    return round(double_faults / service_games, 2)


def _best_of_sets(event: Mapping[str, Any]) -> int:
    tournament = str(event.get("tournament_name") or "").lower()
    # Only men's Grand Slam singles are best-of-five. Do not use a substring
    # check for "men" because "women" contains those letters.
    is_mens_singles = event_league(event) == "ATP"
    if is_mens_singles and any(name in tournament for name in GRAND_SLAM_NAMES):
        return 5
    return 3


def _match_closing_set(event: Mapping[str, Any], side: str) -> bool:
    result = str(event.get("event_final_result") or "0 - 0").replace("–", "-")
    parts = [part.strip() for part in result.split("-")]
    try:
        first_sets = int(parts[0])
        second_sets = int(parts[1])
    except (IndexError, ValueError):
        first_sets = second_sets = 0
    backed_sets, _ = _perspective_pair(first_sets, second_sets, side)
    needed = _best_of_sets(event) // 2 + 1
    return backed_sets == needed - 1


def _ranking_for_player(
    rankings: Optional[Mapping[Any, Any]],
    player_key: Any,
    league: str,
) -> Optional[int]:
    if not rankings or player_key is None:
        return None

    # Version 4.2 accepts either a flat player-key map or nested
    # {"ATP": {...}, "WTA": {...}} maps. The nested form prevents a women's
    # match from accidentally using the wrong tour's standings cache.
    selected: Mapping[Any, Any] = rankings
    nested = rankings.get(league) if isinstance(rankings, Mapping) else None
    if isinstance(nested, Mapping):
        selected = nested

    for candidate in (player_key, str(player_key)):
        if candidate in selected:
            try:
                return int(selected[candidate])
            except (TypeError, ValueError):
                return None
    return None


def build_live_scanner_mapping(
    event: Dict[str, Any],
    backed_player: str,
    rankings: Optional[Mapping[Any, Any]] = None,
) -> LiveMappingResult:
    side, player_key, opponent, _ = _player_side(event, backed_player)
    league = event_league(event)
    competition_group = event_competition_group(event)
    event_type = str(event.get("event_type_type") or "")
    set_number = _parse_set_number(event)
    completed_sets = max(0, set_number - 1)
    tiebreak = _is_tiebreak(event, set_number)
    first_games, second_games = _score_for_set(event, set_number)
    backed_games, _ = _perspective_pair(first_games, second_games, side)
    breaks_by_set = _breaks_suffered_by_set(event, side, completed_sets)

    updates: Dict[str, Any] = {
        "scan_player": backed_player,
        "scan_opponent": opponent,
        "scan_tournament": str(event.get("tournament_name") or ""),
        "scan_event_type": event_type,
        "scan_league": league,
        "scan_competition_group": competition_group,
        "scan_ranking": _ranking_for_player(rankings, player_key, league) or 0,
        "scan_match_closing_set": _match_closing_set(event, side),
        "scan_break_lead": _current_break_lead(event, side, set_number, tiebreak),
        "scan_serving": event.get("event_serve") == side,
        "scan_tiebreak": tiebreak,
        "scan_games_in_set": backed_games,
        "scan_game_score": normalize_game_score(event.get("event_game_result"), side, tiebreak),
        "scan_completed_sets": completed_sets,
        "scan_breaks_by_set": ",".join(str(value) for value in breaks_by_set),
        "scan_breaks_total": _total_breaks_suffered(event, side),
        "scan_break_points_faced": _break_points_faced(event, side, player_key),
        "scan_recent_form": "Unknown",
        "scan_surface_form": "Unknown",
        "scan_source": "live_api",
    }

    api_fields = [
        "Player and opponent",
        "Tournament and competition type",
        "Serving player",
        "Current game score",
        "In-match service statistics",
    ]
    calculated_fields = [
        "Completed sets",
        "Whether this is a match-closing set",
        "Current-set break lead",
        "Tiebreak status",
        "Current-set games won",
        "Breaks suffered by set and in the match",
        "Break points faced",
        "Comfortable-hold percentage",
        "Double faults per service game",
    ]
    manual_fields = [
        "Surface",
        "Recent form and opponent quality",
        "Recent surface evidence",
        "Bankroll",
        "Polymarket price and backed market side",
    ]
    warnings: List[str] = []

    stat_fields = {
        "scan_service_points": ("Service Points Won", "Service points won %"),
        "scan_first_serve_points": ("1st serve points won", "First-serve points won %"),
        "scan_first_serve_in": ("1st serve percentage", "First serves in %"),
    }
    for state_key, (stat_name, label) in stat_fields.items():
        value = _number_from_stat(_stat_record(event, player_key, stat_name))
        if value is None:
            updates[state_key] = 0.0
            manual_fields.append(label)
            warnings.append(f"API Tennis did not return {label.lower()} for this match.")
        else:
            updates[state_key] = value

    comfortable_holds = _comfortable_holds_pct(event, side)
    if comfortable_holds is None:
        updates["scan_comfortable_holds"] = 0.0
        manual_fields.append("Comfortable holds %")
        warnings.append("Comfortable holds could not be calculated because no completed service game was available.")
    else:
        updates["scan_comfortable_holds"] = comfortable_holds

    df_rate = _double_fault_rate(event, side, player_key)
    if df_rate is None:
        updates["scan_df_rate"] = 0.0
        manual_fields.append("Double faults per service game")
        warnings.append("Double-fault rate could not be calculated yet.")
    else:
        updates["scan_df_rate"] = df_rate

    if updates["scan_ranking"] == 0:
        manual_fields.append(f"Official {league} ranking" if league in {"ATP", "WTA"} else "Official ranking")
        warnings.append(
            f"The selected player was not found in the cached {league} standings response."
            if league in {"ATP", "WTA"}
            else "The selected player's ranking tour could not be identified."
        )
    else:
        api_fields.append(f"Official {league} ranking")

    # The livescore payload does not include a trustworthy court surface. Reset it
    # to Unknown instead of silently keeping a believable but incorrect default.
    updates["scan_surface"] = "Unknown"

    # Deduplicate labels while preserving order.
    manual_fields = list(dict.fromkeys(manual_fields))
    warnings = list(dict.fromkeys(warnings))

    return LiveMappingResult(updates, api_fields, calculated_fields, manual_fields, warnings)
