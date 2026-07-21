import unittest

from scanner.reconciliation import (
    AMBIGUOUS,
    FULL_STATS,
    PARTIAL_STATS,
    SCORE_ONLY,
    classify_data_quality,
    name_similarity,
    reconcile_matches,
)


def full_api_event(p1="Carlos Alcaraz", p2="Jannik Sinner", tournament="Wimbledon", event_key=1):
    stats = []
    for key in (101, 202):
        for name, value in (
            ("Service Points Won", "68%"),
            ("1st serve points won", "75%"),
            ("1st serve percentage", "63%"),
        ):
            stats.append(
                {
                    "player_key": key,
                    "stat_period": "Match",
                    "stat_name": name,
                    "stat_value": value,
                }
            )
    return {
        "event_key": event_key,
        "event_first_player": p1,
        "event_second_player": p2,
        "first_player_key": 101,
        "second_player_key": 202,
        "event_type_type": "ATP Singles",
        "tournament_name": tournament,
        "event_date": "2026-07-21",
        "event_time": "18:00",
        "event_final_result": "1 - 0",
        "event_game_result": "30 - 15",
        "event_serve": "First Player",
        "scores": [{"score_set": "1", "score_first": "6", "score_second": "4"}],
        "pointbypoint": [
            {
                "set_number": "Set 1",
                "player_served": "First Player",
                "serve_winner": "First Player",
                "points": [],
            }
        ],
        "statistics": stats,
    }


def pm_row(p1="Carlos Alcaraz", p2="Jannik Sinner", tournament="Wimbledon", event_id="pm1"):
    return {
        "event_id": event_id,
        "event_title": f"{p1} vs {p2} - {tournament}",
        "event_start": "2026-07-21T18:00:00Z",
        "series_slug": tournament,
        "player1": p1,
        "player2": p2,
        "market_id": "m1",
        "market_title": f"Will {p1} win?",
        "market_slug": "market-1",
        "match_winner_market": True,
        "event_score": "1-0",
        "raw_event": {"subtitle": tournament, "seriesSlug": tournament},
    }


class NameMatchingTests(unittest.TestCase):
    def test_accents_are_normalized(self):
        self.assertGreaterEqual(name_similarity("João Fonseca", "Joao Fonseca"), 0.99)

    def test_initial_matches_full_first_name(self):
        self.assertGreaterEqual(name_similarity("A. Zverev", "Alexander Zverev"), 0.93)

    def test_same_surname_wrong_first_name_is_not_safe(self):
        self.assertLess(name_similarity("Venus Williams", "Serena Williams"), 0.82)


class ReconciliationTests(unittest.TestCase):
    def test_reversed_player_order_matches(self):
        api = full_api_event()
        row = reconcile_matches([pm_row(p1="Jannik Sinner", p2="Carlos Alcaraz")], [api])[0]
        self.assertEqual(row.match_status, "MATCHED")
        self.assertTrue(row.reversed_order)
        self.assertEqual(row.data_tier, FULL_STATS)

    def test_ambiguous_duplicate_candidates_are_not_silently_matched(self):
        first = full_api_event(event_key=1)
        second = full_api_event(event_key=2)
        row = reconcile_matches([pm_row()], [first, second])[0]
        self.assertEqual(row.match_status, AMBIGUOUS)

    def test_tournament_breaks_name_tie(self):
        correct = full_api_event(tournament="Wimbledon", event_key=1)
        wrong = full_api_event(tournament="Rome Masters", event_key=2)
        row = reconcile_matches([pm_row(tournament="Wimbledon")], [wrong, correct])[0]
        self.assertEqual(row.match_status, "MATCHED")
        self.assertEqual(row.api_event_key, 1)

    def test_unsafe_second_player_rejected(self):
        api = full_api_event(p1="Venus Williams", p2="Carlos Alcaraz")
        row = reconcile_matches([pm_row(p1="Serena Williams", p2="Carlos Alcaraz")], [api])[0]
        self.assertNotEqual(row.match_status, "MATCHED")


class DataTierTests(unittest.TestCase):
    def test_full_stats(self):
        tier, confidence, _ = classify_data_quality(full_api_event())
        self.assertEqual(tier, FULL_STATS)
        self.assertEqual(confidence, 100.0)

    def test_partial_stats(self):
        event = full_api_event()
        event["statistics"] = []
        tier, confidence, _ = classify_data_quality(event)
        self.assertEqual(tier, PARTIAL_STATS)
        self.assertLess(confidence, 100.0)

    def test_score_only(self):
        event = {
            "event_type_type": "WTA Singles",
            "event_final_result": "1 - 0",
            "scores": [{"score_set": "1", "score_first": "6", "score_second": "4"}],
        }
        tier, _, _ = classify_data_quality(event)
        self.assertEqual(tier, SCORE_ONLY)


if __name__ == "__main__":
    unittest.main()
