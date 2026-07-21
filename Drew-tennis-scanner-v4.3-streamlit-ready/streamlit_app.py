import json
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

from scanner.api_tennis import get_live_events, get_rankings, summarize_live_event
from scanner.live_mapping import (
    build_live_scanner_mapping,
    event_competition_group,
    event_league,
    filter_supported_singles_events,
)
from scanner.database import (
    delete_recommendation,
    init_db,
    load_recommendations,
    save_recommendation,
    update_result,
)
from scanner.decision import Decision, evaluate_match
from scanner.models import MatchInput
from scanner.polymarket import (
    discover_live_tennis_matches,
    extract_bbo_prices,
    extract_display_price,
    get_bbo,
    match_tennis_market,
    search_us_markets,
)
from scanner.reconciliation import (
    AMBIGUOUS,
    FULL_STATS,
    PARTIAL_STATS,
    SCORE_ONLY,
    UNMATCHED,
    coverage_summary,
    load_aliases,
    reconcile_matches,
    save_alias,
)

st.set_page_config(page_title="Tennis Scanner Assistant V4.3", page_icon="🎾", layout="wide")
init_db()


def state_default(key: str, value: Any) -> None:
    if key not in st.session_state:
        st.session_state[key] = value


def queue_scanner_updates(updates: Dict[str, Any], notice: str) -> None:
    """Queue widget-state changes for the beginning of the next script run.

    Streamlit does not allow a widget's session-state value to be changed after
    that widget has been created in the same run. Tabs are all executed on each
    run, so cross-tab buttons must queue changes instead of writing directly to
    scan_* widget keys.
    """
    st.session_state["pending_scanner_updates"] = updates
    st.session_state["pending_scanner_notice"] = notice


def apply_live_match_to_scanner(event: Dict[str, Any], backed_player: str) -> None:
    rankings = st.session_state.get("rankings_by_league", {})
    mapping = build_live_scanner_mapping(event, backed_player, rankings)
    mapping.updates["scan_live_reviewed"] = False
    st.session_state["selected_live_event"] = event
    st.session_state["live_mapping_report"] = mapping.to_dict()
    queue_scanner_updates(
        mapping.updates,
        "Live score and statistics were loaded. Review the fields marked manual before analyzing.",
    )


def attach_polymarket_to_scanner(
    market: Dict[str, Any],
    side_choice: str,
    bbo_prices: Dict[str, Any],
    metadata_price: Any,
) -> None:
    selected_market = dict(market)
    selected_market["selected_side"] = side_choice
    selected_market["bbo_prices"] = bbo_prices
    st.session_state["selected_polymarket"] = selected_market

    selected_price = None
    if side_choice == "Long / YES":
        selected_price = bbo_prices.get("long_buy_cents")
    elif side_choice == "Short / NO":
        selected_price = bbo_prices.get("short_buy_cents")

    if selected_price is None and side_choice != "Attach without changing price":
        selected_price = metadata_price

    updates: Dict[str, Any] = {}
    if selected_price is not None:
        updates["scan_market_price"] = min(max(float(selected_price), 1.0), 99.9)

    queue_scanner_updates(
        updates,
        "Polymarket market attached. Confirm the selected side and price before analyzing.",
    )


def build_match_from_form() -> MatchInput:
    text = st.session_state.get("scan_breaks_by_set", "")
    try:
        breaks_by_set = [int(x.strip()) for x in text.split(",") if x.strip()]
    except ValueError as exc:
        raise ValueError("Use whole numbers separated by commas for breaks suffered by set, such as 1,0.") from exc

    ranking_value = int(st.session_state.get("scan_ranking", 0))
    return MatchInput(
        player=st.session_state["scan_player"],
        opponent=st.session_state["scan_opponent"],
        tournament=st.session_state["scan_tournament"],
        surface=st.session_state["scan_surface"],
        market_price_cents=float(st.session_state["scan_market_price"]),
        bankroll=float(st.session_state["scan_bankroll"]),
        match_closing_set=bool(st.session_state["scan_match_closing_set"]),
        break_lead=int(st.session_state["scan_break_lead"]),
        serving=bool(st.session_state["scan_serving"]),
        tiebreak=bool(st.session_state["scan_tiebreak"]),
        backed_player_games_in_set=int(st.session_state["scan_games_in_set"]),
        current_game_score=st.session_state["scan_game_score"],
        completed_sets=int(st.session_state["scan_completed_sets"]),
        breaks_suffered_by_set=breaks_by_set,
        service_points_won_pct=float(st.session_state["scan_service_points"]),
        first_serve_points_won_pct=float(st.session_state["scan_first_serve_points"]),
        first_serve_in_pct=float(st.session_state["scan_first_serve_in"]),
        breaks_suffered_total=int(st.session_state["scan_breaks_total"]),
        break_points_faced=int(st.session_state["scan_break_points_faced"]),
        comfortable_holds_pct=float(st.session_state["scan_comfortable_holds"]),
        double_faults_per_service_game=float(st.session_state["scan_df_rate"]),
        recent_form_label=st.session_state["scan_recent_form"],
        ranking=ranking_value or None,
        surface_form_label=st.session_state["scan_surface_form"],
        notes=st.session_state["scan_notes"],
    )


def decision_record(match: MatchInput, decision: Decision) -> Dict[str, Any]:
    market = st.session_state.get("selected_polymarket", {})
    return {
        "player": match.player,
        "opponent": match.opponent,
        "tournament": match.tournament,
        "event_type": st.session_state.get("scan_event_type", "Manual"),
        "league": st.session_state.get("scan_league", "Unknown"),
        "competition_group": st.session_state.get("scan_competition_group", "Manual"),
        "market_price_cents": match.market_price_cents,
        "status": decision.status,
        "stability_score": decision.score,
        "required_score": decision.minimum_score,
        "stake_pct": decision.stake_pct,
        "stake_amount": decision.stake_amount,
        "bankroll": match.bankroll,
        "notes": match.notes,
        "source": st.session_state.get("scan_source", "manual"),
        "market_title": market.get("market_title"),
        "market_slug": market.get("market_slug"),
        "market_side": market.get("selected_side"),
    }


def render_decision(match: MatchInput, decision: Decision) -> None:
    status_box = st.success if decision.status == "TRADE" else st.warning if decision.status == "WAIT" else st.error
    status_box(decision.status)
    a, b, c = st.columns(3)
    a.metric("Stability Score", f"{decision.score:.1f}/100" if decision.score else "Not scored")
    b.metric("Required Score", f"{decision.minimum_score:.1f}" if decision.minimum_score else "Hard rules first")
    c.metric("Suggested stake", f"${decision.stake_amount:.2f} ({decision.stake_pct * 100:.0f}%)")
    st.write(decision.reason)

    left, right = st.columns(2)
    with left:
        st.markdown("#### Passed")
        for item in decision.passed:
            st.write("✅", item)
    with right:
        st.markdown("#### Risks / blockers")
        for item in decision.concerns:
            st.write("⚠️", item)

    if decision.score_parts:
        score_df = pd.DataFrame(
            [{"Factor": factor, "Points": points} for factor, points in decision.score_parts.items()]
        ).sort_values("Points", ascending=False)
        st.markdown("#### Score breakdown")
        st.dataframe(score_df, width="stretch", hide_index=True)

    if st.button("Save this recommendation to paper log", type="primary", key="save_current_recommendation"):
        row_id = save_recommendation(decision_record(match, decision))
        st.session_state["last_saved_id"] = row_id
        st.success(f"Saved to the paper log as row {row_id}.")


# Persistent scanner defaults
for key, value in {
    "scan_player": "Example Player",
    "scan_opponent": "Example Opponent",
    "scan_tournament": "Tennis Event",
    "scan_event_type": "Manual",
    "scan_league": "Unknown",
    "scan_competition_group": "Manual",
    "scan_surface": "Unknown",
    "scan_ranking": 0,
    "scan_bankroll": 100.0,
    "scan_market_price": 98.0,
    "scan_match_closing_set": True,
    "scan_break_lead": 1,
    "scan_serving": True,
    "scan_tiebreak": False,
    "scan_games_in_set": 5,
    "scan_game_score": "0-0",
    "scan_completed_sets": 1,
    "scan_breaks_by_set": "1",
    "scan_service_points": 67.0,
    "scan_first_serve_points": 75.0,
    "scan_first_serve_in": 63.0,
    "scan_breaks_total": 1,
    "scan_break_points_faced": 3,
    "scan_comfortable_holds": 65.0,
    "scan_df_rate": 0.10,
    "scan_recent_form": "Unknown",
    "scan_surface_form": "Unknown",
    "scan_notes": "",
    "scan_source": "manual",
    "scan_live_reviewed": False,
}.items():
    state_default(key, value)

# Apply queued cross-tab changes before any scan widgets are created.
pending_updates = st.session_state.pop("pending_scanner_updates", None)
if pending_updates:
    for pending_key, pending_value in pending_updates.items():
        st.session_state[pending_key] = pending_value
    st.session_state.pop("last_match_input", None)
    st.session_state.pop("last_decision", None)

pending_notice = st.session_state.pop("pending_scanner_notice", None)
if pending_notice:
    st.session_state["scanner_notice"] = pending_notice

st.title("🎾 Tennis Scanner Assistant")
st.caption("Version 4.3: Polymarket-first live tennis discovery, API Tennis reconciliation, data-quality tiers, manual scanning, and paper-trade logging. It does not place real trades.")

tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    ["Scan a match", "Trade log", "Coverage monitor", "Live API feed", "Polymarket US", "Diagnostics"]
)

with tab1:
    st.subheader("Analyze a match")
    scanner_notice = st.session_state.pop("scanner_notice", None)
    if scanner_notice:
        st.info(scanner_notice)
    st.caption("Tournament level is not part of the decision score. The selected player’s official ATP or WTA ranking is the player-quality input.")

    mapping_report = st.session_state.get("live_mapping_report") if st.session_state.get("scan_source") == "live_api" else None
    if mapping_report:
        st.markdown("#### Live-data mapping report")
        m1, m2, m3 = st.columns(3)
        with m1:
            st.success("Loaded directly from API Tennis")
            for item in mapping_report.get("api_fields", []):
                st.write("✅", item)
        with m2:
            st.info("Calculated from score and point-by-point data")
            for item in mapping_report.get("calculated_fields", []):
                st.write("🧮", item)
        with m3:
            st.warning("Still requires confirmation")
            for item in mapping_report.get("manual_fields", []):
                st.write("✍️", item)
        for warning in mapping_report.get("warnings", []):
            st.warning(warning)

    with st.form("scan_form"):
        c1, c2, c3 = st.columns(3)
        with c1:
            st.text_input("Player being backed", key="scan_player")
            st.text_input("Opponent", key="scan_opponent")
            st.text_input("Tournament", key="scan_tournament")
            st.selectbox("Surface", ["Unknown", "Hard", "Clay", "Grass", "Indoor"], key="scan_surface")
            st.number_input("Official ATP/WTA ranking (0 if unknown)", min_value=0, key="scan_ranking")
        with c2:
            st.number_input("Current bankroll ($)", min_value=0.0, step=1.0, key="scan_bankroll")
            st.number_input("Polymarket YES price (cents)", min_value=1.0, max_value=99.9, step=0.1, key="scan_market_price")
            st.checkbox("Winning this set wins the match", key="scan_match_closing_set")
            st.number_input("Break lead", min_value=0, max_value=5, key="scan_break_lead")
            st.checkbox("Backed player is serving", key="scan_serving")
            st.checkbox("Current set is a tiebreak", key="scan_tiebreak")
            st.number_input("Backed player games won in current set", min_value=0, max_value=7, key="scan_games_in_set")
            st.selectbox(
                "Current game score (backed player first)",
                ["0-0", "15-0", "30-0", "40-0", "0-15", "15-15", "30-15", "40-15", "0-30", "15-30", "30-30", "40-30", "0-40", "15-40", "30-40", "Deuce", "Ad-In", "Ad-Out"],
                key="scan_game_score",
            )
        with c3:
            st.number_input("Completed sets", min_value=0, max_value=4, key="scan_completed_sets")
            st.text_input("Breaks suffered in completed sets (comma separated)", key="scan_breaks_by_set")
            st.number_input("Service points won %", 0.0, 100.0, step=0.1, key="scan_service_points")
            st.number_input("First-serve points won %", 0.0, 100.0, step=0.1, key="scan_first_serve_points")
            st.number_input("First serves in %", 0.0, 100.0, step=0.1, key="scan_first_serve_in")
            st.number_input("Total breaks suffered", 0, 20, key="scan_breaks_total")
            st.number_input("Break points faced", 0, 50, key="scan_break_points_faced")
            st.number_input("Comfortable holds %", 0.0, 100.0, step=0.1, key="scan_comfortable_holds")
            st.number_input("Double faults per service game", 0.0, 5.0, step=0.01, key="scan_df_rate")

        c4, c5, c6 = st.columns(3)
        with c4:
            st.selectbox("Recent form + opponent quality", ["Unknown", "Excellent", "Strong", "Good", "Mixed", "Weak", "Very poor"], key="scan_recent_form")
        with c5:
            st.selectbox("Recent surface evidence", ["Unknown", "Strong", "Neutral", "Weak"], key="scan_surface_form")
        with c6:
            st.text_area("Notes", key="scan_notes")
        if st.session_state.get("scan_source") == "live_api":
            st.checkbox(
                "I reviewed the fields that API Tennis cannot supply automatically",
                key="scan_live_reviewed",
            )
        submitted = st.form_submit_button("Analyze match", type="primary", width="stretch")

    if submitted:
        try:
            if st.session_state.get("scan_source") == "live_api" and not st.session_state.get("scan_live_reviewed"):
                raise ValueError("Review the manual fields and check the confirmation box before analyzing this live match.")
            match_input = build_match_from_form()
            decision = evaluate_match(match_input)
            st.session_state["last_match_input"] = match_input
            st.session_state["last_decision"] = decision
        except ValueError as exc:
            st.error(str(exc))

    if "last_match_input" in st.session_state and "last_decision" in st.session_state:
        render_decision(st.session_state["last_match_input"], st.session_state["last_decision"])

with tab2:
    st.subheader("Paper-trading log")
    log_df = load_recommendations()
    if log_df.empty:
        st.info("No recommendations saved yet.")
    else:
        st.dataframe(log_df, width="stretch", hide_index=True)
        st.download_button(
            "Download log as CSV",
            log_df.to_csv(index=False).encode("utf-8"),
            "tennis_scanner_log.csv",
            "text/csv",
        )
        st.markdown("#### Update or delete a row")
        c1, c2, c3, c4 = st.columns(4)
        valid_ids = [int(x) for x in log_df["id"].tolist()]
        with c1:
            row_id = st.selectbox("Log row ID", valid_ids)
        with c2:
            result = st.selectbox("Result", ["WIN", "LOSS", "VOID", "OPEN"])
        with c3:
            pnl = st.number_input("Profit / loss ($)", value=0.0, step=0.01)
        with c4:
            st.write("")
            st.write("")
            if st.button("Update result"):
                if update_result(int(row_id), result, pnl):
                    st.success("Result updated.")
                    st.rerun()
                else:
                    st.error("That row could not be found.")
        if st.button("Delete selected row"):
            if delete_recommendation(int(row_id)):
                st.success("Row deleted.")
                st.rerun()

with tab3:
    st.subheader("Polymarket-first coverage monitor")
    st.caption(
        "Polymarket defines the complete tradable match list. API Tennis is then matched to each market for live score and statistics. "
        "Partial, score-only, ambiguous, and unmatched events remain visible instead of disappearing."
    )
    st.info(
        "Only FULL_STATS matches may be loaded into the Version 4.2 decision engine. "
        "The other tiers are logged for coverage analysis but are not treated as trade signals."
    )

    try:
        coverage_default_key = st.secrets.get("API_TENNIS_KEY", "")
    except Exception:
        coverage_default_key = ""
    coverage_api_key = st.text_input(
        "API Tennis key for reconciliation",
        value=coverage_default_key,
        type="password",
        key="coverage_api_tennis_key",
    )

    if st.button("Scan all live Polymarket tennis matches", type="primary", key="run_coverage_scan"):
        try:
            with st.spinner("Discovering Polymarket markets and reconciling API Tennis events..."):
                discovery = discover_live_tennis_matches(limit=50, max_pages=10)
                all_api_events = get_live_events(coverage_api_key)
                supported_api_events = filter_supported_singles_events(all_api_events)
                reconciled = reconcile_matches(
                    discovery.matches,
                    supported_api_events,
                    aliases=load_aliases(),
                )

                st.session_state["coverage_discovery"] = {
                    "matches": discovery.matches,
                    "sources": discovery.sources,
                    "errors": discovery.errors,
                }
                st.session_state["coverage_api_events"] = supported_api_events
                st.session_state["coverage_rows"] = [row.to_dict() for row in reconciled]

                leagues_needed = {event_league(event) for event in supported_api_events}
                rankings_by_league: Dict[str, Dict[str, int]] = {}
                ranking_errors: Dict[str, str] = {}
                for league in sorted(leagues_needed & {"ATP", "WTA"}):
                    try:
                        rankings_by_league[league] = get_rankings(coverage_api_key, league)
                    except Exception as ranking_exc:
                        rankings_by_league[league] = {}
                        ranking_errors[league] = str(ranking_exc)
                st.session_state["rankings_by_league"] = rankings_by_league
                st.session_state["coverage_ranking_errors"] = ranking_errors

            st.success(
                f"Coverage scan completed: {len(discovery.matches)} live Polymarket tennis event(s), "
                f"{len(supported_api_events)} supported API Tennis live event(s)."
            )
        except Exception as exc:
            st.error(f"Coverage scan failed: {exc}")

    coverage_rows = st.session_state.get("coverage_rows", [])
    discovery_state = st.session_state.get("coverage_discovery", {})
    coverage_matches = discovery_state.get("matches", [])
    coverage_api_events = st.session_state.get("coverage_api_events", [])

    if discovery_state.get("errors"):
        with st.expander("Discovery source warnings"):
            for error in discovery_state["errors"]:
                st.warning(error)
    if discovery_state.get("sources"):
        with st.expander("Polymarket discovery source counts"):
            st.json(discovery_state["sources"])
    for league, message in st.session_state.get("coverage_ranking_errors", {}).items():
        st.warning(f"{league} rankings could not be cached: {message}")

    if coverage_rows:
        summary = coverage_summary(coverage_rows)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Live Polymarket matches", summary["polymarket_matches"])
        m2.metric("Matched to API Tennis", summary["matched"])
        m3.metric("Match-winner markets", summary["match_winner_markets"])
        m4.metric("Unmatched / ambiguous", summary["unmatched"] + summary["ambiguous"])

        q1, q2, q3, q4 = st.columns(4)
        q1.metric("FULL_STATS", summary["full_stats"])
        q2.metric("PARTIAL_STATS", summary["partial_stats"])
        q3.metric("SCORE_ONLY", summary["score_only"])
        q4.metric("AMBIGUOUS", summary["ambiguous"])

        tier_filter = st.multiselect(
            "Data tiers to display",
            [FULL_STATS, PARTIAL_STATS, SCORE_ONLY, UNMATCHED],
            default=[FULL_STATS, PARTIAL_STATS, SCORE_ONLY, UNMATCHED],
            key="coverage_tier_filter",
        )
        status_filter = st.multiselect(
            "Match statuses to display",
            ["MATCHED", AMBIGUOUS, UNMATCHED],
            default=["MATCHED", AMBIGUOUS, UNMATCHED],
            key="coverage_status_filter",
        )
        filtered_rows = [
            row for row in coverage_rows
            if row.get("data_tier") in tier_filter and row.get("match_status") in status_filter
        ]
        table_rows = []
        for row in filtered_rows:
            table_rows.append({
                "Polymarket match": f"{row.get('player1') or '?'} vs {row.get('player2') or '?'}",
                "Polymarket score": row.get("polymarket_score"),
                "API Tennis match": (
                    f"{row.get('api_player1')} vs {row.get('api_player2')}"
                    if row.get("api_player1") or row.get("api_player2") else "No reliable match"
                ),
                "API score": row.get("api_score"),
                "Tournament": row.get("api_tournament"),
                "Match confidence": row.get("confidence"),
                "Data confidence": row.get("data_confidence"),
                "Market confidence": row.get("market_confidence"),
                "Data tier": row.get("data_tier"),
                "Status": row.get("match_status"),
                "Winner market": "Yes" if row.get("match_winner_market") else "No",
                "Reason": row.get("reason"),
            })
        st.dataframe(pd.DataFrame(table_rows), width="stretch", hide_index=True)

        st.markdown("#### Inspect one Polymarket match")
        labels = {
            index: (
                f"{row.get('player1') or '?'} vs {row.get('player2') or '?'} | "
                f"{row.get('data_tier')} | {row.get('match_status')} | {row.get('confidence', 0):.1f}%"
            )
            for index, row in enumerate(coverage_rows)
        }
        selected_index = st.selectbox(
            "Coverage row",
            options=list(labels),
            format_func=lambda value: labels[value],
            key="coverage_selected_row",
        )
        selected = coverage_rows[selected_index]
        pm_index = selected.get("source_index")
        api_index = selected.get("api_index")
        pm_row = coverage_matches[pm_index] if isinstance(pm_index, int) and 0 <= pm_index < len(coverage_matches) else None
        api_event = coverage_api_events[api_index] if isinstance(api_index, int) and 0 <= api_index < len(coverage_api_events) else None

        detail_left, detail_right = st.columns(2)
        with detail_left:
            st.markdown("##### Polymarket")
            st.write(f"**Match:** {selected.get('player1') or '?'} vs {selected.get('player2') or '?'}")
            st.write(f"**Event:** {selected.get('polymarket_event_title') or 'Unknown'}")
            st.write(f"**Score:** {selected.get('polymarket_score') or 'Unavailable'}")
            st.write(f"**Match-winner market:** {'Found' if selected.get('match_winner_market') else 'Not identified'}")
            st.write(f"**Market confidence:** {selected.get('market_confidence', 0):.1f}%")
            if pm_row:
                with st.expander("Raw Polymarket event and market"):
                    st.json({"event": pm_row.get("raw_event"), "market": pm_row.get("raw_market")})
        with detail_right:
            st.markdown("##### API Tennis")
            st.write(f"**Status:** {selected.get('match_status')}")
            st.write(f"**Match confidence:** {selected.get('confidence', 0):.1f}%")
            st.write(f"**Data tier:** {selected.get('data_tier')}")
            st.write(f"**Data confidence:** {selected.get('data_confidence', 0):.1f}%")
            st.write(selected.get("reason") or "")
            if api_event:
                with st.expander("Raw matched API Tennis event"):
                    st.json(api_event)

        if selected.get("match_status") == "MATCHED" and selected.get("data_tier") == FULL_STATS and api_event:
            backed_player = st.radio(
                "Player to evaluate from this matched event",
                [str(api_event.get("event_first_player") or "First player"), str(api_event.get("event_second_player") or "Second player")],
                horizontal=True,
                key=f"coverage_backed_player_{selected_index}",
            )
            action1, action2 = st.columns(2)
            with action1:
                if st.button("Load FULL_STATS match into scanner", type="primary", key=f"coverage_load_{selected_index}"):
                    apply_live_match_to_scanner(api_event, backed_player)
                    st.rerun()
            with action2:
                if pm_row and selected.get("match_winner_market"):
                    bbo_payload = get_bbo(pm_row.get("market_slug")) if pm_row.get("market_slug") else {}
                    bbo_prices = extract_bbo_prices(bbo_payload)
                    metadata_price = extract_display_price(pm_row)
                    side_choice = st.radio(
                        "Market side for the backed player",
                        ["Long / YES", "Short / NO", "Attach without changing price"],
                        horizontal=True,
                        key=f"coverage_side_{selected_index}",
                    )
                    if bbo_prices.get("long_buy_cents") is not None:
                        st.write(f"Long/YES buy: **{bbo_prices['long_buy_cents']:.2f}¢**")
                    if bbo_prices.get("short_buy_cents") is not None:
                        st.write(f"Short/NO buy: **{bbo_prices['short_buy_cents']:.2f}¢**")
                    if st.button("Attach Polymarket market", key=f"coverage_attach_{selected_index}"):
                        attach_polymarket_to_scanner(pm_row, side_choice, bbo_prices, metadata_price)
                        st.rerun()
        else:
            st.warning(
                "This event cannot be loaded into the trade decision engine. "
                "It remains visible for coverage logging because its match or statistics are incomplete."
            )

        with st.expander("Add a confirmed player-name alias"):
            st.caption("Use only after manually confirming that two differently written names are the same player. Then rerun the coverage scan.")
            alias_name = st.text_input("Polymarket/API alias", key="coverage_alias_name")
            canonical_name = st.text_input("Canonical full player name", key="coverage_canonical_name")
            if st.button("Save confirmed alias", key="coverage_save_alias"):
                try:
                    save_alias(alias_name, canonical_name)
                    st.success("Alias saved. Rerun the coverage scan to apply it.")
                except ValueError as exc:
                    st.error(str(exc))
    elif "coverage_rows" in st.session_state:
        st.info("The scan completed but no live Polymarket tennis matches were returned.")

with tab4:
    st.subheader("Live tennis feed")
    st.caption(
        "Men’s and women’s singles are supported across ATP/WTA Tour, Challenger, and ITF. "
        "Doubles, junior, exhibition, and unsupported formats remain excluded."
    )
    st.info(
        "The same scanner rules are currently applied to every singles category. "
        "League and competition group are saved with each paper trade so ATP, WTA, Challenger, and ITF results can be measured separately before automation."
    )
    enabled_groups = st.multiselect(
        "Competition groups to show",
        ["Tour", "Challenger", "ITF"],
        default=["Tour", "Challenger", "ITF"],
        key="live_competition_groups",
    )
    try:
        default_key = st.secrets.get("API_TENNIS_KEY", "")
    except Exception:
        default_key = ""
    api_key = st.text_input("API Tennis key", value=default_key, type="password", key="api_tennis_key")

    if st.button("Fetch live tennis events", type="primary"):
        try:
            all_events = get_live_events(api_key)
            supported_events = filter_supported_singles_events(all_events, enabled_groups)
            st.session_state["live_events"] = supported_events
            st.session_state["live_events_excluded"] = len(all_events) - len(supported_events)

            leagues_needed = {event_league(event) for event in supported_events}
            rankings_by_league: Dict[str, Dict[str, int]] = {}
            ranking_errors: Dict[str, str] = {}
            for league in sorted(leagues_needed & {"ATP", "WTA"}):
                try:
                    rankings_by_league[league] = get_rankings(api_key, league)
                except Exception as ranking_exc:
                    rankings_by_league[league] = {}
                    ranking_errors[league] = str(ranking_exc)
            st.session_state["rankings_by_league"] = rankings_by_league
            st.session_state["ranking_fetch_errors"] = ranking_errors

            group_counts = {
                group: sum(1 for event in supported_events if event_competition_group(event) == group)
                for group in ("Tour", "Challenger", "ITF")
            }
            league_counts = {
                league: sum(1 for event in supported_events if event_league(event) == league)
                for league in ("ATP", "WTA")
            }
            st.session_state["live_group_counts"] = group_counts
            st.session_state["live_league_counts"] = league_counts
            st.success(
                f"Fetched {len(all_events)} live event(s); {len(supported_events)} supported singles match(es) are shown "
                f"({league_counts['ATP']} men, {league_counts['WTA']} women)."
            )
        except Exception as exc:
            st.error(f"Could not fetch live events: {exc}")

    if st.session_state.get("live_events_excluded"):
        st.info(
            f"Excluded {st.session_state['live_events_excluded']} doubles, junior, exhibition, disabled-group, or unsupported live event(s)."
        )
    for league, message in st.session_state.get("ranking_fetch_errors", {}).items():
        st.warning(f"Live matches loaded, but {league} rankings could not be fetched: {message}")

    events: List[Dict[str, Any]] = st.session_state.get("live_events", [])
    if events:
        for index, event in enumerate(events):
            summary = summarize_live_event(event)
            with st.container(border=True):
                st.markdown(f"### {summary['player1']} vs {summary['player2']}")
                st.write(f"**Tournament:** {summary['tournament'] or 'Unknown'}")
                st.write(f"**Match sets:** {summary['score']}")
                st.write(f"**Current game / tiebreak:** {summary['game_score']}")
                st.write(f"**Status:** {summary['status']}")
                st.write(f"**Serving:** {summary['serving']}")
                st.write(f"**Event type:** {summary['event_type']}")
                chosen = st.radio(
                    "Player to evaluate",
                    [summary["player1"], summary["player2"]],
                    horizontal=True,
                    key=f"live_player_{index}",
                )
                c1, c2, c3 = st.columns(3)
                with c1:
                    st.button(
                        "Load live data into scanner",
                        key=f"load_live_{index}",
                        on_click=apply_live_match_to_scanner,
                        args=(event, chosen),
                        help="Loads and calculates the available live score, serving, break, and service-stat fields before the page reruns.",
                    )
                with c2:
                    if st.button("Find Polymarket US match", key=f"find_pm_{index}"):
                        try:
                            st.session_state[f"pm_matches_{index}"] = match_tennis_market(
                                summary["player1"],
                                summary["player2"],
                                league=event_league(event),
                                competition_group=event_competition_group(event),
                            )
                        except Exception as exc:
                            st.error(f"Polymarket US lookup failed: {exc}")
                with c3:
                    with st.expander("Raw API data"):
                        st.json(event)

                matches = st.session_state.get(f"pm_matches_{index}", [])
                if matches:
                    st.success(f"Found {len(matches)} possible Polymarket US market(s).")
                    for market_index, market in enumerate(matches[:5]):
                        price = extract_display_price(market)
                        label = f"{market.get('market_title') or market.get('event_title')}"
                        st.write(f"**{label}**")
                        bbo_payload = get_bbo(market.get("market_slug")) if market.get("market_slug") else {}
                        bbo_prices = extract_bbo_prices(bbo_payload)
                        if bbo_prices.get("long_buy_cents") is not None:
                            st.write(f"Long/YES buy estimate: **{bbo_prices['long_buy_cents']:.2f}¢**")
                        if bbo_prices.get("short_buy_cents") is not None:
                            st.write(f"Short/NO buy estimate: **{bbo_prices['short_buy_cents']:.2f}¢**")
                        if price is not None:
                            st.write(f"Price found in market metadata: {price:.2f}¢")
                        side_choice = st.radio(
                            "Which market side represents the backed player?",
                            ["Long / YES", "Short / NO", "Attach without changing price"],
                            horizontal=True,
                            key=f"pm_side_{index}_{market_index}",
                        )
                        st.button(
                            "Use this market",
                            key=f"use_pm_{index}_{market_index}",
                            on_click=attach_polymarket_to_scanner,
                            args=(market, side_choice, bbo_prices, price),
                            help="Queues this market and price for the scanner on the next rerun.",
                        )
                        if bbo_payload:
                            with st.expander("Best bid / offer response"):
                                st.json(bbo_payload)
                elif f"pm_matches_{index}" in st.session_state:
                    st.info("No matching active tennis market was found on Polymarket US.")
    elif "live_events" in st.session_state:
        st.info("No live events returned.")

with tab5:
    st.subheader("Polymarket US public search")
    st.caption("Read-only. Uses gateway.polymarket.us. No wallet, private key, or trading credentials are used.")
    query = st.text_input("Search events and markets", "tennis", key="pm_query")
    if st.button("Search Polymarket US"):
        try:
            st.session_state["pm_search_results"] = search_us_markets(query, limit=25, pages=2)
        except Exception as exc:
            st.error(f"Could not search Polymarket US: {exc}")

    results = st.session_state.get("pm_search_results", [])
    if results:
        rows = []
        for market in results:
            rows.append({
                "event": market.get("event_title"),
                "market": market.get("market_title"),
                "slug": market.get("market_slug"),
                "live": market.get("event_live"),
                "price_cents": extract_display_price(market),
                "volume": market.get("volume"),
                "liquidity": market.get("liquidity"),
            })
        st.success(f"Found {len(rows)} market result(s).")
        st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)
    elif "pm_search_results" in st.session_state:
        st.info("No matching Polymarket US events or markets were returned.")

with tab6:
    st.subheader("Diagnostics")
    st.write("Use this page when a live service is not behaving as expected.")
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("#### Local components")
        st.success("Decision engine imported")
        st.success("SQLite paper log initialized")
        st.success("Polymarket US module imported")
        st.write(f"Saved paper-log rows: {len(load_recommendations())}")
    with c2:
        st.markdown("#### Current session")
        st.write(f"Live events cached: {len(st.session_state.get('live_events', []))}")
        st.write(f"A decision is cached: {'Yes' if 'last_decision' in st.session_state else 'No'}")
        st.write(f"A Polymarket market is attached: {'Yes' if st.session_state.get('selected_polymarket') else 'No'}")
        st.write(f"Pending scanner update: {'Yes' if st.session_state.get('pending_scanner_updates') else 'No'}")
        ranking_cache = st.session_state.get("rankings_by_league", {})
        st.write(f"ATP ranking records cached: {len(ranking_cache.get('ATP', {}))}")
        st.write(f"WTA ranking records cached: {len(ranking_cache.get('WTA', {}))}")
        st.write(f"A live mapping report exists: {'Yes' if st.session_state.get('live_mapping_report') else 'No'}")
    if st.session_state.get("selected_polymarket"):
        with st.expander("Attached Polymarket market"):
            st.json(st.session_state["selected_polymarket"])

st.divider()
st.caption("Experimental tool. Keep it in paper-trading and manual-confirmation mode until it has been tested on a large sample.")
