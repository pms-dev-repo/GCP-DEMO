from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st

from core.config import get_default_client_code, load_client_config
from services.email_service import send_registration_card_email
from services.guest_service import load_guests, _parse_guest_date
from services.registration_card_service import (
    RegistrationCardError,
    create_or_get_registration_card,
    list_registration_cards,
    retry_final_document,
)
from services.registration_card_documents import download_card_pdf


def _hotel_today(config: dict[str, Any]) -> date:
    timezone_name = (
        (config.get("client") or {}).get("timezone")
        or config.get("timezone")
        or (config.get("property") or {}).get("timezone")
        or "UTC"
    )
    try:
        hotel_timezone = ZoneInfo(str(timezone_name).strip())
    except (ZoneInfoNotFoundError, ValueError):
        hotel_timezone = ZoneInfo("UTC")
    return datetime.now(hotel_timezone).date()


def _filter_arrivals(
    guests: list[dict[str, Any]], arrival_from: date, arrival_to: date,
) -> list[dict[str, Any]]:
    arrivals = []
    for guest in guests:
        if guest.get("movement") != "Arrivals":
            continue
        arrival = _parse_guest_date((guest.get("stay") or {}).get("arrival_date"))
        if arrival is not None and arrival_from <= arrival <= arrival_to:
            arrivals.append(guest)
    return arrivals


def _status_badge(status: str) -> str:
    colors = {
        "Ready": ("#ECFDF5", "#047857"),
        "Generated": ("#EFF6FF", "#1D4ED8"),
        "Sent": ("#FFF7ED", "#C2410C"),
        "Opened": ("#F5F3FF", "#6D28D9"),
        "Signed": ("#ECFDF5", "#047857"),
    }
    background, foreground = colors.get(status, ("#F3F4F6", "#4B5563"))
    return (
        f'<span style="display:inline-block;padding:3px 9px;'
        f'border-radius:999px;background:{background};color:{foreground};'
        f'font-size:11px;font-weight:700">{status}</span>'
    )


def _matches(guest: dict[str, Any], term: str) -> bool:
    if not term:
        return True

    needle = term.casefold()
    values = (
        guest.get("full_name"),
        guest.get("confirmation_number"),
        guest.get("email"),
        guest.get("room"),
        guest.get("document_number"),
    )
    return any(needle in str(value or "").casefold() for value in values)


def _cards_by_guest(
    cards: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Build an in-memory lookup and avoid one Supabase query per guest."""
    lookup: dict[str, dict[str, Any]] = {}
    for card in cards:
        guest_id = str(card.get("guest_id") or "")
        if guest_id and guest_id not in lookup:
            lookup[guest_id] = card
    return lookup


def _render_guest_list(
    guests: list[dict[str, Any]],
    cards_by_guest: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    st.markdown("### Upcoming arrivals")

    search = st.text_input(
        "Search reservation",
        placeholder="Guest, confirmation, room, email or document",
        label_visibility="collapsed",
    )

    arrivals = [
        guest
        for guest in guests
        if guest.get("movement") == "Arrivals" and _matches(guest, search)
    ]
    st.caption(f"{len(arrivals)} matching arrival(s)")
    if not any(str(guest["id"]) == st.session_state.get("registration_selected_guest_id") for guest in arrivals):
        st.session_state.registration_selected_guest_id = str(arrivals[0]["id"]) if arrivals else None

    if not arrivals:
        st.info("No arrivals match the selected dates and search.")
        return []

    with st.container(height=660, border=False):
        for guest in arrivals:
            guest_id = str(guest["id"])
            selected = (
                st.session_state.get("registration_selected_guest_id")
                == guest_id
            )
            card = cards_by_guest.get(guest_id)
            status = str(card.get("status")) if card else "Ready"
            stay = guest.get("stay", {})

            with st.container(border=True):
                st.markdown(
                    f"**{guest.get('full_name', 'Unknown guest')}**"
                )
                st.caption(
                    f"Confirmation {guest.get('confirmation_number', '—')} · "
                    f"Room {guest.get('room') or 'TBA'} · "
                    f"Arrival {stay.get('arrival_date', '—')}"
                )
                st.markdown(_status_badge(status), unsafe_allow_html=True)

                if st.button(
                    "Selected" if selected else "Open Registration Card",
                    key=f"registration_open_{guest_id}",
                    type="primary" if selected else "secondary",
                    disabled=selected,
                    use_container_width=True,
                ):
                    st.session_state.registration_selected_guest_id = guest_id
                    st.rerun()
    return arrivals


def _render_summary(
    guest: dict[str, Any],
    cards_by_guest: dict[str, dict[str, Any]],
) -> None:
    guest_id = str(guest["id"])
    card = cards_by_guest.get(guest_id)
    stay = guest.get("stay", {})

    st.markdown("### Registration Card")
    st.caption(
        "Generate a unique card, send the secure link, and capture the "
        "guest's completed form and signature."
    )

    with st.container(border=True):
        left, right = st.columns(2)
        left.metric(
            "Correlative",
            (
                card.get("registration_card_number", "Assigned on generation")
                if card
                else "Assigned on generation"
            ),
        )
        right.metric("Status", card.get("status", "Ready") if card else "Ready")

        st.markdown("---")
        detail_left, detail_right = st.columns(2)

        detail_left.write(f"**Guest:** {guest.get('full_name', '—')}")
        detail_left.write(
            f"**Confirmation:** {guest.get('confirmation_number', '—')}"
        )
        detail_left.write(f"**Email:** {guest.get('email') or 'Missing'}")
        detail_left.write(
            f"**Document:** {guest.get('document_type', '—')} "
            f"{guest.get('document_number', '—')}"
        )

        detail_right.write(f"**Arrival:** {stay.get('arrival_date', '—')}")
        detail_right.write(f"**Departure:** {stay.get('departure_date', '—')}")
        detail_right.write(f"**Room type:** {guest.get('room_type', '—')}")
        detail_right.write(
            f"**Guests:** {stay.get('adults', 0)} adult(s), "
            f"{stay.get('children', 0)} child(ren)"
        )

    with st.container(border=True):
        st.markdown("### Workflow")

        if st.button(
            "1. Generate Registration Card",
            key=f"registration_generate_{guest_id}",
            type="primary",
            disabled=card is not None,
            use_container_width=True,
        ):
            with st.spinner("Generating registration card..."):
                created = create_or_get_registration_card(guest)

            st.toast(
                f"{created['registration_card_number']} generated.",
                icon="✅",
            )
            st.rerun()

        if card:
            st.text_input(
                "Guest form link",
                value=card["public_url"],
                disabled=True,
                key=f"registration_link_{guest_id}",
            )

            if st.button(
                "2. Send Form by Email",
                key=f"registration_send_{guest_id}",
                disabled=(
                    not guest.get("email")
                    or card.get("status") == "Signed"
                ),
                use_container_width=True,
            ):
                try:
                    with st.spinner("Simulating guest email..."):
                        sent = send_registration_card_email(guest, card)
                except RegistrationCardError as exc:
                    st.error(str(exc))
                else:
                    if sent:
                        st.toast(f"Email simulated for {guest['email']}.", icon="📧")
                        st.rerun()
                    st.error("The guest does not have an email address.")

            st.link_button(
                "3. Open Guest Form",
                card["public_url"],
                use_container_width=True,
            )

            if card.get("status") == "Signed":
                response = card.get("response", {})
                st.success(
                    "The guest completed and signed this registration card.",
                    icon="✅",
                )
                st.write(
                    f"**Signed by:** {response.get('typed_signature', '—')}"
                )
                st.write(f"**Signed at:** {response.get('signed_at', '—')}")
                st.write(
                    f"**Country:** {response.get('country', '—')} · "
                    f"**Document:** {response.get('document_type', '—')} "
                    f"{response.get('document_number', '—')}"
                )
                document = card.get("final_document") or {}
                if document.get("status") == "Stored":
                    st.success("PDF generated and stored.")
                    try:
                        st.download_button(
                            "Download final PDF",
                            data=download_card_pdf(card),
                            file_name=f"{card['registration_card_number']}.pdf",
                            mime="application/pdf",
                            key=f"registration_download_{guest_id}",
                            on_click="ignore",
                            use_container_width=True,
                        )
                    except Exception:
                        st.warning("The stored PDF is temporarily unavailable. Refresh to try again.")
                else:
                    st.warning("Registration completed. Final PDF generation/storage is pending.")
                    if st.button("Generate / retry final PDF", key=f"registration_pdf_{guest_id}"):
                        updated = retry_final_document(card["registration_card_number"])
                        if updated.get("document_pending"):
                            st.error("The final PDF could not be saved in this demo session. Please retry.")
                        else:
                            st.rerun()
            else:
                st.info(
                    "Waiting for the guest to complete and sign the form."
                )


def _render_history(cards: list[dict[str, Any]]) -> None:
    st.markdown("### Recent Registration Cards")

    if not cards:
        st.caption("No registration cards have been generated yet.")
        return

    rows = []
    for card in cards[:20]:
        guest = card.get("guest", {})
        rows.append(
            {
                "Correlative": card.get("registration_card_number"),
                "Guest": guest.get("full_name"),
                "Confirmation": card.get("confirmation_number"),
                "Status": card.get("status"),
                "Generated": card.get("generated_at"),
                "Sent": card.get("sent_at"),
                "Signed": card.get("completed_at"),
                "PDF": (card.get("final_document") or {}).get("status", "Pending" if card.get("status") == "Signed" else "—"),
                "Delivery": "Simulated" if card.get("sent_at") else "—",
            }
        )

    st.dataframe(rows, use_container_width=True, hide_index=True)


def render() -> None:
    st.markdown("# Registration Cards")

    client_code = str(
        st.session_state.get(
            "active_client_code",
            get_default_client_code(),
        )
    )
    config = load_client_config(client_code)
    hotel_today = _hotel_today(config)
    st.caption(f"Digital pre-registration cards for {config.get('client', {}).get('name', client_code)} · {hotel_today.strftime('%d %B %Y')}")
    from_col, to_col = st.columns(2)
    arrival_from = from_col.date_input("Arrival From", value=hotel_today, key=f"registration_arrival_from_{client_code}")
    arrival_to = to_col.date_input("Arrival To", value=hotel_today, key=f"registration_arrival_to_{client_code}")
    st.button("Refresh registration cards", key="registration_refresh")
    if arrival_from is None or arrival_to is None or arrival_from > arrival_to:
        st.warning("Select an Arrival To date on or after Arrival From.")
        st.caption("0 matching arrival(s)")
        st.session_state.registration_selected_guest_id = None
        return
    guests = load_guests(client_code, arrival_from=arrival_from, arrival_to=arrival_to)
    arrivals = _filter_arrivals(guests, arrival_from, arrival_to)

    # One Supabase query per page render instead of one query per guest.
    cards = list_registration_cards()
    cards_lookup = _cards_by_guest(cards)

    list_col, detail_col = st.columns([0.38, 0.62], gap="large")

    with list_col:
        visible_arrivals = _render_guest_list(arrivals, cards_lookup)

    with detail_col:
        selected_guest = next((guest for guest in visible_arrivals
            if str(guest["id"]) == st.session_state.get("registration_selected_guest_id")), None)
        if selected_guest:
            _render_summary(selected_guest, cards_lookup)
        else:
            st.info("Select an arrival to prepare its registration card.")

    st.markdown("---")
    _render_history(cards)
