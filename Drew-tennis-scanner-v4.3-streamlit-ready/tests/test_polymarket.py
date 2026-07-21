import unittest
from unittest.mock import patch

from scanner.polymarket import discover_live_tennis_matches


def event(event_id, p1, p2, title=None):
    return {
        "id": event_id,
        "slug": f"event-{event_id}",
        "title": title or f"{p1} vs {p2}",
        "category": "sports",
        "subcategory": "tennis",
        "live": True,
        "active": True,
        "closed": False,
        "score": "1-0",
        "participants": [{"name": p1, "role": "player"}, {"name": p2, "role": "player"}],
        "markets": [
            {
                "id": f"m-{event_id}",
                "slug": f"m-{event_id}",
                "question": f"Will {p1} win the match?",
                "marketType": "moneyline",
                "active": True,
                "closed": False,
            },
            {
                "id": f"total-{event_id}",
                "question": "Total games over 22.5?",
                "marketType": "total",
            },
        ],
    }


class DiscoveryTests(unittest.TestCase):
    def fake_get(self, path, params=None):
        params = params or {}
        offset = int(params.get("offset", 0))
        page = int(params.get("page", 1))
        if path == "/v2/sports/tennis/events":
            return {"events": [event("1", "Player A", "Player B")]} if offset == 0 else {"events": []}
        if path == "/v1/events":
            # Duplicate event 1 plus an event omitted by the sport endpoint.
            return {"events": [event("1", "Player A", "Player B"), event("2", "Player C", "Player D")]} if offset == 0 else {"events": []}
        if path == "/v2/leagues":
            return {"leagues": []}
        if path == "/v1/search":
            return {"events": [event("2", "Player C", "Player D")]} if page == 1 else {"events": []}
        raise AssertionError(f"Unexpected path {path}")

    @patch("scanner.polymarket._get")
    def test_sources_are_paginated_and_deduplicated(self, mocked_get):
        mocked_get.side_effect = self.fake_get
        result = discover_live_tennis_matches(limit=50, max_pages=3)
        self.assertEqual(len(result.matches), 2)
        self.assertEqual({row["event_id"] for row in result.matches}, {"1", "2"})
        self.assertTrue(all(row["match_winner_market"] for row in result.matches))
        self.assertTrue(all("Total games" not in str(row["market_title"]) for row in result.matches))

    @patch("scanner.polymarket._get")
    def test_sport_endpoint_events_do_not_need_tennis_word_in_title(self, mocked_get):
        bare = event("3", "Player E", "Player F")
        bare.pop("category", None)
        bare.pop("subcategory", None)

        def fake(path, params=None):
            params = params or {}
            if path == "/v2/sports/tennis/events":
                return {"events": [bare]} if int(params.get("offset", 0)) == 0 else {"events": []}
            if path == "/v1/events":
                return {"events": []}
            if path == "/v2/leagues":
                return {"leagues": []}
            if path == "/v1/search":
                return {"events": []}
            raise AssertionError(path)

        mocked_get.side_effect = fake
        result = discover_live_tennis_matches(limit=50, max_pages=2)
        self.assertEqual(len(result.matches), 1)
        self.assertEqual(result.matches[0]["event_id"], "3")


if __name__ == "__main__":
    unittest.main()
