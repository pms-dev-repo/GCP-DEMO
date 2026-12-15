from __future__ import annotations

from datetime import date, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

import streamlit as st

from core.config import get_active_client_code, load_client_config
from services.auth_service import current_user
from services.guest_sms_service import (
    SmsLoadError,
    load_sms_departures,
    personalize_message,
    send_recipient_message,
    sms_guest_name,
)
from services.twilio_service import sms_segment_info


DEFAULT_TEMPLATE = (
    "Dear {{guest_name}}, thank you for staying with us at {{hotel_name}}. "
    "We hope to welcome you back soon. Reply STOP to opt out."
)


def _recipient_label(guest: dict[str, Any]) -> str:
    return " · ".join(value for value in (
        sms_guest_name(guest),
        f"Room {guest.get('room')}" if guest.get("room") else "",
        str(guest.get("phone_masked") or ""),
    ) if value)


def _send_selected(*, recipients: list[dict[str, Any]], template: str,
                   hotel_name: str, client_code: str, mode: str) -> tuple[int, int]:
    actor = current_user()
    if not actor:
        raise RuntimeError("Your session has expired.")
    batch_id = str(uuid4()) if mode == "bulk" else None
    sent = 0
    failed = 0
    for guest in recipients:
        try:
            send_recipient_message(
                client_code=client_code,
                guest=guest,
                body=personalize_message(template, guest, hotel_name),
                send_mode=mode,
                sent_by=actor.id,
                batch_id=batch_id,
            )
            sent += 1
        except Exception:
            # Provider details, phone numbers, and guest data are intentionally hidden.
            failed += 1
    return sent, failed


def render() -> None:
    client_code = get_active_client_code()
    config = load_client_config(client_code)
    client_config = config.get("client") or {}
    sms_config = config.get("guest_sms") or {}
    hotel_name = str(client_config.get("name") or "the hotel")
    max_bulk = int(sms_config.get("max_bulk_recipients") or 100)

    st.markdown("## Guest SMS")
    st.caption("Send departure messages using live OPERA reservations and Twilio")
    selected_date = st.date_input(
        "Departure date", value=date.today() + timedelta(days=1), key="sms_departure_date"
    )
    if not isinstance(selected_date, date):
        st.warning("Select one departure date.")
        return

    refresh = st.button(
        "Update from OPERA", key="sms_refresh_from_opera",
        help="Reload the selected departure date, including current guest phone numbers.",
    )
    try:
        with st.spinner("Loading departures from OPERA..."):
            if refresh:
                load_sms_departures.clear(client_code, selected_date)
                st.session_state["sms_recipient_refresh"] = uuid4().hex
            recipients = load_sms_departures(client_code, selected_date)
    except SmsLoadError as exc:
        st.error(str(exc))
        return
    except Exception:
        st.error("Guest SMS could not be loaded. Choose Update from OPERA to try again.")
        return

    if refresh:
        st.success("Departures and SMS eligibility updated.")

    eligible = [guest for guest in recipients if guest.get("eligible")]
    ineligible = [guest for guest in recipients if not guest.get("eligible")]
    for column, (label, value) in zip(
        st.columns(3),
        (("Departures", len(recipients)), ("Eligible", len(eligible)), ("Not eligible", len(ineligible))),
    ):
        column.metric(label, value)

    rows = [{
        "Guest": sms_guest_name(guest),
        "Room": guest.get("room", ""),
        "Confirmation": guest.get("confirmation_number", ""),
        "Phone": guest.get("phone_masked", "—"),
        "SMS eligibility": "Eligible" if guest.get("eligible") else guest.get("ineligible_reason", "Not eligible"),
    } for guest in recipients]
    selected_guests: list[dict[str, Any]] = []
    row_ids = tuple(str(guest["id"]) for guest in recipients)
    table_scope = sha256(repr((client_code, selected_date, row_ids)).encode()).hexdigest()
    if rows:
        st.caption("Select one or more guests in the table to preview their messages.")
        event = st.dataframe(
            rows, width="stretch", hide_index=True, key=f"sms_departures_{table_scope}",
            on_select="rerun", selection_mode="multi-row",
        )
        selected_guests = [
            recipients[index] for index in sorted(set(event.selection.rows))
            if 0 <= index < len(recipients)
        ]
    else:
        st.info("No operational departures were found for this date.")

    st.markdown("### Message")
    previous_defaults = {
        DEFAULT_TEMPLATE.replace("{{guest_name}}", field)
        for field in ("{{first_name}}", "{{salutation}}")
    }
    if st.session_state.get("sms_production_template") in previous_defaults:
        st.session_state.sms_production_template = DEFAULT_TEMPLATE
    template = st.text_area(
        "SMS content", value=DEFAULT_TEMPLATE, height=125, key="sms_production_template",
        help=("Available fields: {{salutation}}, {{guest_name}}, {{guest_title}}, "
              "{{first_name}}, {{hotel_name}}, {{arrival_date}}, {{departure_date}}"),
    )
    messages = [personalize_message(template, guest, hotel_name) for guest in selected_guests]
    selection_scope = sha256(repr((
        table_scope, tuple(str(guest["id"]) for guest in selected_guests),
    )).encode()).hexdigest()
    review_key = sha256(repr((
        selection_scope,
        messages,
        tuple((guest.get("phone_hash"), guest.get("eligible")) for guest in selected_guests),
        st.session_state.get("sms_recipient_refresh"),
    )).encode()).hexdigest()
    with st.container(border=True):
        st.markdown("**Personalized preview**")
        if selected_guests:
            index = 0
            if len(selected_guests) > 1:
                index = st.selectbox(
                    "Preview for", range(len(selected_guests)),
                    format_func=lambda item: _recipient_label(selected_guests[item]),
                    key=f"sms_preview_{selection_scope}",
                )
            guest = selected_guests[index]
            preview = messages[index]
            st.caption(_recipient_label(guest))
            st.write(preview or "—")
            segments, encoding = sms_segment_info(preview)
            st.caption(f"{len(preview)} characters · estimated {segments} SMS segment(s) · {encoding}")
            if not guest.get("eligible"):
                st.warning(guest.get("ineligible_reason") or "This guest is not eligible for SMS.")
        else:
            st.info("Select a guest in the table to see their personalized message.")

    selected_guest = selected_guests[0] if len(selected_guests) == 1 else None
    on_demand_tab, bulk_tab = st.tabs(["On demand", "Bulk send"])
    with on_demand_tab:
        can_send = bool(selected_guest and selected_guest.get("eligible") and messages[0].strip())
        confirmed = False
        if can_send:
            confirmed = st.checkbox(
                "I confirm this guest should receive this SMS", key=f"sms_single_confirm_{review_key}",
            )
        if st.button(
            "Send SMS", type="primary", key="sms_send_single",
            disabled=not (can_send and confirmed),
        ) and selected_guest and can_send and confirmed:
            with st.spinner("Sending SMS..."):
                sent, failed = _send_selected(
                    recipients=[selected_guest], template=template,
                    hotel_name=hotel_name, client_code=client_code, mode="on_demand",
                )
            if sent:
                st.success("The SMS was accepted for delivery.")
            if failed:
                st.error("The SMS could not be sent. Review the Twilio and audit configuration.")

    with bulk_tab:
        count = len(selected_guests)
        blocked = sum(not guest.get("eligible") for guest in selected_guests)
        st.caption(f"{count} selected · maximum {max_bulk} per batch")
        if blocked:
            st.warning(f"Deselect {blocked} ineligible guest(s) in the table before sending.")
        if count > max_bulk:
            st.warning(f"Reduce the selection to {max_bulk} guests or fewer.")
        can_send = 0 < count <= max_bulk and not blocked and all(message.strip() for message in messages)
        confirmed = False
        if can_send:
            confirmed = st.checkbox(
                f"I confirm sending this message to {count} selected guests",
                key=f"sms_bulk_confirm_{review_key}",
            )
        if st.button(
            f"Send {count} SMS", type="primary", key="sms_send_bulk",
            disabled=not (can_send and confirmed),
        ) and can_send and confirmed:
            with st.spinner("Sending SMS batch..."):
                sent, failed = _send_selected(
                    recipients=selected_guests,
                    template=template, hotel_name=hotel_name,
                    client_code=client_code, mode="bulk",
                )
            if sent:
                st.success(f"{sent} SMS accepted for delivery.")
            if failed:
                st.warning(f"{failed} message(s) failed. No automatic retry was attempted.")
