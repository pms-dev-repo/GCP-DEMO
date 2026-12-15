from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from components.guest_list import render_guest_list
from components.stay_filter import render_stay_filter
from components.workspace import render_workspace
from services.guest_service import filter_guests_by_stay_dates
from utils.state import ensure_selected_guest


def render(
    guests: list[dict], *, workspace: Callable[[list[dict]], None] = render_workspace,
    arrivals_only: bool = False, card_statuses: Callable[[list[dict]], dict[str, str]] | None = None,
) -> None:
    render_stay_filter(arrivals_only=arrivals_only)
    if arrivals_only:
        guests = [guest for guest in guests if guest.get('movement') == 'Arrivals']
    filtered_guests = filter_guests_by_stay_dates(
        guests=guests,
        arrival_from=st.session_state.applied_arrival_from,
        arrival_to=st.session_state.applied_arrival_to,
        departure_from=st.session_state.applied_departure_from,
        departure_to=st.session_state.applied_departure_to,
    )
    ensure_selected_guest(filtered_guests)

    left, right = st.columns([0.23, 0.77], gap="large")
    with left:
        statuses = card_statuses(filtered_guests) if card_statuses else None
        render_guest_list(filtered_guests, arrivals_only=arrivals_only, statuses=statuses)
    with right:
        if not filtered_guests:
            st.info("No arrivals were found for the selected dates." if arrivals_only else
                    "No arrivals or departures were found for the selected date ranges.")
        elif (
            st.session_state.selected_guest_id is None
            and len(st.session_state.get("selected_guest_ids", set())) == 0
        ):
            st.markdown(
                """
                <div class="empty-workspace-card">
                    <div class="empty-workspace-icon">▤</div>
                    <div class="empty-workspace-title">Please select a reservation</div>
                    <div class="empty-workspace-text">
                        Choose a reservation to view its details and document workflow.
                    </div>
                </div>
                """,
                unsafe_allow_html=True,
            )
        else:
            workspace(filtered_guests)
