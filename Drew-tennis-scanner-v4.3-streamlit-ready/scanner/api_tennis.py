from typing import Any, Dict, List

import requests

BASE_URL = "https://api.api-tennis.com/tennis/"
VALID_RANKING_TOURS = {"ATP", "WTA"}


def _request(api_key: str, method: str, **params: Any) -> Any:
    if not api_key:
        raise ValueError("API Tennis key is missing.")
    response = requests.get(
        BASE_URL,
        params={"method": method, "APIkey": api_key, **params},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not payload.get("success"):
        raise RuntimeError(payload.get("error", f"API Tennis {method} request failed."))
    return payload.get("result", [])


def get_live_events(api_key: str) -> List[Dict[str, Any]]:
    result = _request(api_key, "get_livescore")
    return result if isinstance(result, list) else []


def get_rankings(api_key: str, tour: str) -> Dict[str, int]:
    """Return a player-key-to-ranking map for ATP or WTA standings."""
    normalized_tour = str(tour or "").strip().upper()
    if normalized_tour not in VALID_RANKING_TOURS:
        raise ValueError("Ranking tour must be ATP or WTA.")

    result = _request(api_key, "get_standings", event_type=normalized_tour)
    rankings: Dict[str, int] = {}
    if not isinstance(result, list):
        return rankings

    for row in result:
        player_key = row.get("player_key")
        place = row.get("place")
        if player_key is None or place is None:
            continue
        try:
            rankings[str(player_key)] = int(place)
        except (TypeError, ValueError):
            continue
    return rankings


def get_atp_rankings(api_key: str) -> Dict[str, int]:
    return get_rankings(api_key, "ATP")


def get_wta_rankings(api_key: str) -> Dict[str, int]:
    return get_rankings(api_key, "WTA")


def summarize_live_event(event: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "player1": event.get("event_first_player") or "Unknown",
        "player2": event.get("event_second_player") or "Unknown",
        "tournament": event.get("tournament_name") or "",
        "score": event.get("event_final_result") or "Live",
        "game_score": event.get("event_game_result") or "0 - 0",
        "status": event.get("event_status") or "Live",
        "event_type": event.get("event_type_type") or "",
        "serving": event.get("event_serve") or "Unknown",
        "first_player_key": event.get("first_player_key"),
        "second_player_key": event.get("second_player_key"),
    }
