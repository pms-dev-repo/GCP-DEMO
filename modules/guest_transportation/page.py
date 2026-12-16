from __future__ import annotations

from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st

from core.config import get_active_client_code, load_client_config
from services.demo_errors import DemoDataError
from services.guest_transportation_service import (
    load_transportation_guests,
    save_transportation_assignment,
)
from modules.guest_transportation.daily_planner_excel import (
    DailyPlannerExportError,
    build_daily_planner_excel,
    list_daily_planner_history_dates,
    load_daily_planner_excel,
    load_daily_planner_history,
)
from modules.guest_transportation.pdf_export import build_operational_board_pdf


DATE_FORMATS = ("%b %d, %Y", "%Y-%m-%d", "%d %B %Y")


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = str(value).strip()
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            continue
    return None


def _direction(guest: dict[str, Any]) -> str:
    movement = str(guest.get("movement") or "").strip().lower()
    return "Arrival" if movement in {"arrival", "arrivals"} else "Departure"


def _movement_date(guest: dict[str, Any]) -> date | None:
    stay = guest.get("stay", {}) or {}
    if _direction(guest) == "Arrival":
        return _parse_date(stay.get("arrival_date"))
    return _parse_date(stay.get("departure_date"))


def _pax(guest: dict[str, Any]) -> int:
    stay = guest.get("stay", {}) or {}
    return int(stay.get("adults") or 0) + int(stay.get("children") or 0)


def _linked_reservations(guest: dict[str, Any]) -> list[dict[str, Any]]:
    linked = guest.get("linked_reservations") or []
    return [dict(item) for item in linked if isinstance(item, dict)]


def _linked_summary(guest: dict[str, Any]) -> str:
    parts: list[str] = []
    for linked in _linked_reservations(guest):
        confirmation = str(linked.get("confirmation_number") or "").strip()
        name = str(linked.get("guest_name") or "").strip()
        room = str(linked.get("room") or "").strip()
        pax = int(linked.get("adults") or 0) + int(linked.get("children") or 0)
        label = " - ".join(value for value in (confirmation, name) if value)
        details = ", ".join(
            value for value in (f"Room {room}" if room else "", f"{pax} pax") if value
        )
        parts.append(f"{label} ({details})" if details else label)
    return "; ".join(part for part in parts if part)


def _default_record(guest: dict[str, Any]) -> dict[str, Any]:
    record = {
        "guest_id": str(guest.get("id")),
        # Reservation notes are displayed separately and must never be copied into
        # GCP's editable operational note.
        "notes": "",
        "updated_at": None,
    }
    assignment = guest.get("transport_assignment", {}) or {}
    if assignment.get("notes") is not None:
        record["notes"] = str(assignment.get("notes") or "")
    record["updated_at"] = assignment.get("updated_at")
    return record


def _store_key(client_code: str) -> str:
    return f"guest_transportation_records_{client_code}"


def _records(client_code: str) -> dict[str, dict[str, Any]]:
    key = _store_key(client_code)
    st.session_state.setdefault(key, {})
    return st.session_state[key]


def _record_for_guest(
    client_code: str,
    guest: dict[str, Any],
) -> dict[str, Any]:
    records = _records(client_code)
    guest_id = str(guest.get("id"))

    if guest_id not in records:
        records[guest_id] = _default_record(guest)
    else:
        assignment = guest.get("transport_assignment", {}) or {}
        if assignment.get("updated_at") and (
            assignment.get("updated_at") != records[guest_id].get("updated_at")
        ):
            records[guest_id]["notes"] = str(assignment.get("notes") or "")
            records[guest_id]["updated_at"] = assignment.get("updated_at")

    return records[guest_id]


def _save_record(
    client_code: str,
    guest: dict[str, Any],
    payload: dict[str, Any],
) -> None:
    records = _records(client_code)
    guest_id = str(guest.get("id"))
    saved = save_transportation_assignment(
        client_code,
        guest_id,
        {"notes": str(payload.get("notes") or "").strip()},
    )
    records[guest_id] = {
        **records.get(guest_id, {}),
        "notes": str(payload.get("notes") or "").strip(),
        "updated_at": saved.get("updated_at")
        or datetime.now().isoformat(timespec="seconds"),
    }


def _requirement_badge(required: bool, direction: str) -> str:
    bg, fg = (("#ECFDF5", "#047857") if required else ("#F3F4F6", "#6B7280"))
    label = f"{direction} required" if required else "Not required"
    return (
        f'<span style="display:inline-block;padding:4px 10px;'
        f'border-radius:999px;background:{bg};color:{fg};'
        f'font-size:11px;font-weight:700">{label}</span>'
    )


def _matches(
    guest: dict[str, Any],
    record: dict[str, Any],
    search: str,
) -> bool:
    if not search:
        return True

    needle = search.casefold()
    values = (
        guest.get("full_name"),
        guest.get("confirmation_number"),
        guest.get("room"),
        guest.get("email"),
        guest.get("vip_code"),
        guest.get("source_code"),
        guest.get("market_code"),
        guest.get("travel_group_id"),
        _linked_summary(guest),
        (guest.get("transport") or {}).get("carrier"),
        (guest.get("transport") or {}).get("transport_number"),
        (guest.get("transport") or {}).get("station"),
        record.get("notes"),
    )
    return any(needle in str(value or "").casefold() for value in values)


def _render_metrics(
    guests: list[dict[str, Any]],
    client_code: str,
    direction: str = "All",
) -> None:
    records = [_record_for_guest(client_code, guest) for guest in guests]

    total = len(records)
    required = sum(
        1
        for guest in guests
        if bool((guest.get("transport") or {}).get("transportation_required"))
    )
    with_carrier = sum(
        1 for guest in guests if (guest.get("transport") or {}).get("carrier")
    )
    with_transport_number = sum(
        1
        for guest in guests
        if (guest.get("transport") or {}).get("transport_number")
    )
    with_notes = sum(1 for record in records if str(record.get("notes") or "").strip())

    columns = st.columns(6)
    passengers = sum(_pax(guest) for guest in guests)
    if direction == "Arrival":
        metrics = (
            ("Arrivals", total),
            ("Pickups required", required),
            ("Passengers", passengers),
            ("With carrier", with_carrier),
            ("Transport no.", with_transport_number),
            ("Operational notes", with_notes),
        )
    elif direction == "Departure":
        metrics = (
            ("Departures", total),
            ("Drop-offs required", required),
            ("Passengers", passengers),
            ("With carrier", with_carrier),
            ("Transport no.", with_transport_number),
            ("Operational notes", with_notes),
        )
    else:
        metrics = (
            ("Transfers", total),
            ("Required", required),
            ("Passengers", passengers),
            ("With carrier", with_carrier),
            ("Transport no.", with_transport_number),
            ("Operational notes", with_notes),
        )
    for column, (label, value) in zip(columns, metrics):
        column.metric(label, value)


def _render_filters(
    key_prefix: str,
    direction: str = "All",
) -> tuple[str, str, str]:
    include_direction = direction == "All"
    row1 = st.columns([1, 1, 1.7] if include_direction else [1, 1.7])
    status_column = 1 if include_direction else 0
    search_column = 2 if include_direction else 1
    direction_filter = direction
    if include_direction:
        direction_filter = row1[1].selectbox(
            "Direction",
            ("All", "Arrival", "Departure"),
            key=f"transport_{key_prefix}_direction_filter",
        )
    status_filter = row1[status_column].selectbox(
        "Requirement",
        ("All", "Required", "Not required"),
        key=f"transport_{key_prefix}_status_filter",
    )
    search = row1[search_column].text_input(
        "Search",
        placeholder="Guest, room, carrier, transport number or notes",
        key=f"transport_{key_prefix}_search",
    )

    return direction_filter, status_filter, search


def _filtered_guests(
    guests: list[dict[str, Any]],
    client_code: str,
    direction_filter: str,
    status_filter: str,
    search: str,
) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []

    for guest in guests:
        record = _record_for_guest(client_code, guest)

        if direction_filter != "All" and _direction(guest) != direction_filter:
            continue
        required = bool((guest.get("transport") or {}).get("transportation_required"))
        if status_filter == "Required" and not required:
            continue
        if status_filter == "Not required" and required:
            continue
        if not _matches(guest, record, search):
            continue

        result.append(guest)

    result.sort(
        key=lambda guest: (
            str((guest.get("transport") or {}).get("eta") or ""),
            str(guest.get("full_name") or ""),
        )
    )
    return result


def _render_transfer_list(
    guests: list[dict[str, Any]],
    client_code: str,
    selection_state_key: str,
    widget_prefix: str,
) -> None:
    if not guests:
        st.info("No transportation records match the current filters.")
        return

    with st.container(height=680, border=False):
        for guest in guests:
            guest_id = str(guest.get("id"))
            record = _record_for_guest(client_code, guest)
            selected = (
                str(st.session_state.get(selection_state_key) or "")
                == guest_id
            )

            with st.container(border=True):
                transport = guest.get("transport", {}) or {}
                required = bool(transport.get("transportation_required"))
                top_left, top_right = st.columns([0.72, 0.28])
                top_left.markdown(
                    f"**{guest.get('full_name', 'Unknown guest')}**"
                )
                top_right.markdown(
                    _requirement_badge(required, _direction(guest)),
                    unsafe_allow_html=True,
                )

                st.caption(
                    f"{_direction(guest)} · "
                    f"{transport.get('eta') or 'Time TBA'} · "
                    f"Carrier {transport.get('carrier') or '—'} · "
                    f"Transport {transport.get('transport_number') or '—'} · "
                    f"Room {guest.get('room') or 'TBA'} · "
                    f"{_pax(guest)} pax"
                )
                linked = _linked_reservations(guest)
                if guest.get("travel_group_id"):
                    st.caption(
                        f"👥 Travelling together · "
                        f"{guest.get('travel_group_size') or len(linked) + 1} reservations · "
                        f"{guest.get('travel_group_id')}"
                    )

                if st.button(
                    "Selected" if selected else "Manage transfer",
                    key=f"transport_{widget_prefix}_open_{guest_id}",
                    type="primary" if selected else "secondary",
                    disabled=selected,
                    use_container_width=True,
                ):
                    st.session_state[selection_state_key] = guest_id
                    st.rerun()


def _render_transfer_editor(
    guest: dict[str, Any],
    client_code: str,
) -> None:
    guest_id = str(guest.get("id"))
    record = _record_for_guest(client_code, guest)
    stay = guest.get("stay", {}) or {}
    transport = guest.get("transport", {}) or {}
    direction = _direction(guest)
    required = bool(transport.get("transportation_required"))

    st.markdown("### Transfer details")

    with st.container(border=True):
        detail_left, detail_right, detail_codes = st.columns([1.1, 1, 0.8])
        detail_left.write(f"**Guest:** {guest.get('full_name', '—')}")
        detail_left.write(
            f"**Confirmation:** {guest.get('confirmation_number', '—')}"
        )
        detail_left.write(f"**Room:** {guest.get('room') or 'TBA'}")
        detail_left.write(f"**Passengers:** {_pax(guest)}")

        detail_right.write(f"**Direction:** {_direction(guest)}")
        detail_right.write(
            f"**Date:** {_movement_date(guest) or '—'}"
        )
        detail_right.write(
            f"**Arrival:** {stay.get('arrival_date', '—')}"
        )
        detail_right.write(
            f"**Departure:** {stay.get('departure_date', '—')}"
        )

        detail_codes.write(f"**VIP Code:** {guest.get('vip_code') or '—'}")
        detail_codes.write(f"**Source Code:** {guest.get('source_code') or '—'}")
        detail_codes.write(f"**Market Code:** {guest.get('market_code') or '—'}")

        linked = _linked_reservations(guest)
        if guest.get("travel_group_id"):
            st.info(
                f"Travelling together · "
                f"{guest.get('travel_group_size') or len(linked) + 1} reservations · "
                f"{guest.get('travel_group_id')}"
            )
            linked_rows = [
                {
                    "Guest": item.get("guest_name"),
                    "Confirmation": item.get("confirmation_number"),
                    "Room": item.get("room"),
                    "Arrival": item.get("arrival_date"),
                    "Departure": item.get("departure_date"),
                    "Pax": int(item.get("adults") or 0)
                    + int(item.get("children") or 0),
                }
                for item in linked
            ]
            if linked_rows:
                st.dataframe(
                    linked_rows,
                    use_container_width=True,
                    hide_index=True,
                    height=min(210, 38 + len(linked_rows) * 35),
                )

    st.markdown(f"### {'Pick Up' if direction == 'Arrival' else 'Drop off'}")
    with st.container(border=True):
        row1 = st.columns(3)
        row1[0].caption("Date")
        row1[0].markdown(f"**{_movement_date(guest) or '—'}**")
        row1[1].caption("Time")
        row1[1].markdown(f"**{transport.get('eta') or '—'}**")
        row1[2].caption("Type")
        row1[2].markdown(f"**{transport.get('source_type') or '—'}**")

        row2 = st.columns(3)
        row2[0].caption("Station")
        row2[0].markdown(f"**{transport.get('station') or '—'}**")
        row2[1].caption("Carrier")
        row2[1].markdown(f"**{transport.get('carrier') or '—'}**")
        row2[2].caption("Transport Number")
        row2[2].markdown(f"**{transport.get('transport_number') or '—'}**")

        st.caption("Reservation Notes")
        st.markdown(f"**{transport.get('opera_notes') or '—'}**")
        st.markdown(
            _requirement_badge(required, "Pick up" if direction == "Arrival" else "Drop off"),
            unsafe_allow_html=True,
        )
        st.caption("Read-only · Demo reservation fixture")

    with st.form(f"transport_editor_{guest_id}"):
        notes = st.text_area(
            "Operational notes",
            value=str(record.get("notes") or ""),
            height=110,
        )

        submitted = st.form_submit_button(
            "Save operational notes",
            type="primary",
            use_container_width=True,
        )

    if submitted:
        try:
            _save_record(
                client_code,
                guest,
                {"notes": notes.strip()},
            )
        except Exception as exc:
            st.error(f"Operational notes could not be saved: {exc}")
        else:
            st.toast("Operational notes saved for this session.", icon="✅")
            st.rerun()

    if record.get("updated_at"):
        st.caption(f"Last updated: {record['updated_at']}")


def _operational_rows(
    guests: list[dict[str, Any]],
    client_code: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for guest in guests:
        record = _record_for_guest(client_code, guest)
        transport = guest.get("transport", {}) or {}
        rows.append(
            {
                "Date": _movement_date(guest),
                "Time": transport.get("eta"),
                "Direction": _direction(guest),
                "Guest": guest.get("full_name"),
                "Confirmation": guest.get("confirmation_number"),
                "Room": guest.get("room"),
                "Pax": _pax(guest),
                "VIP Code": guest.get("vip_code"),
                "Source Code": guest.get("source_code"),
                "Market Code": guest.get("market_code"),
                "Travel Group": guest.get("travel_group_id"),
                "Linked Reservations": _linked_summary(guest),
                "Required": "Yes" if transport.get("transportation_required") else "No",
                "Type": transport.get("source_type"),
                "Station": transport.get("station"),
                "Carrier": transport.get("carrier"),
                "Transport Number": transport.get("transport_number"),
                "Reservation Notes": transport.get("opera_notes"),
                "Operational Notes": record.get("notes"),
            }
        )
    return rows


def _render_operational_table(
    rows: list[dict[str, Any]],
) -> None:
    st.markdown("### Daily Planner")
    for label, direction in (("Arrivals", "Arrival"), ("Departures", "Departure")):
        direction_rows = [
            {key: value for key, value in row.items() if key != "Direction"}
            for row in rows
            if row.get("Direction") == direction
        ]
        st.markdown(f"#### {label} ({len(direction_rows)})")
        if direction_rows:
            st.dataframe(
                direction_rows,
                use_container_width=True,
                hide_index=True,
                height=min(420, 38 + len(direction_rows) * 35),
            )
        else:
            st.info(f"No {label.casefold()} match the current filters.")


def _render_direction_workflow(
    guests: list[dict[str, Any]],
    client_code: str,
    direction: str,
) -> None:
    direction_guests = [
        guest for guest in guests if _direction(guest) == direction
    ]
    key_prefix = direction.casefold()
    selection_state_key = f"transport_{key_prefix}_selected_guest_id"

    _render_metrics(direction_guests, client_code, direction)
    st.markdown("---")
    direction_filter, status_filter, search = _render_filters(
        key_prefix,
        direction,
    )
    filtered = _filtered_guests(
        direction_guests,
        client_code,
        direction_filter,
        status_filter,
        search,
    )

    if filtered:
        selected_id = str(st.session_state.get(selection_state_key) or "")
        available_ids = {str(guest.get("id")) for guest in filtered}
        if selected_id not in available_ids:
            st.session_state[selection_state_key] = str(filtered[0].get("id"))

    list_col, detail_col = st.columns([0.39, 0.61], gap="large")
    with list_col:
        st.markdown(f"### {direction} transfers")
        _render_transfer_list(
            filtered,
            client_code,
            selection_state_key,
            key_prefix,
        )

    with detail_col:
        selected_guest_id = str(
            st.session_state.get(selection_state_key) or ""
        )
        selected_guest = next(
            (
                guest
                for guest in filtered
                if str(guest.get("id")) == selected_guest_id
            ),
            None,
        )
        if selected_guest:
            _render_transfer_editor(selected_guest, client_code)
        else:
            article = "an" if direction == "Arrival" else "a"
            st.info(
                f"Select {article} {direction.casefold()} transfer to manage it."
            )


def _render_operational_board(
    guests: list[dict[str, Any]],
    client_code: str,
    property_name: str,
    business_date: date,
) -> None:
    _render_metrics(guests, client_code)
    st.markdown("---")
    direction_filter, status_filter, search = _render_filters(
        "board"
    )
    filtered = _filtered_guests(
        guests,
        client_code,
        direction_filter,
        status_filter,
        search,
    )
    rows = _operational_rows(filtered, client_code)
    pdf_bytes = build_operational_board_pdf(
        property_name,
        business_date,
        business_date,
        rows,
    )
    st.download_button(
        "Export Daily Planner to PDF",
        data=pdf_bytes,
        file_name=f"daily_planner_{business_date:%Y%m%d}.pdf",
        mime="application/pdf",
        key="transport_operational_board_pdf",
    )
    if st.button("Prepare Daily Planner Excel", key="prepare_daily_planner_excel"):
        try:
            with st.spinner("Preparing the Daily Planner Excel..."):
                workbook = load_daily_planner_excel(client_code, business_date)
            st.download_button(
                "Download Daily Planner Excel",
                data=workbook,
                file_name=f"daily_planner_{business_date:%Y%m%d}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                key="download_daily_planner_excel",
                on_click="ignore",
            )
        except DailyPlannerExportError as exc:
            st.error(str(exc))
        except Exception:
            st.error("The Daily Planner Excel could not be generated. Please try again.")
    _render_operational_table(rows)


def _load_selected_transportation_guests(
    client_code: str,
    arrival_date: date,
    departure_date: date,
) -> list[dict[str, Any]]:
    arrival_batch = load_transportation_guests(client_code, arrival_date)
    departure_batch = (
        arrival_batch
        if departure_date == arrival_date
        else load_transportation_guests(client_code, departure_date)
    )
    arrivals = [
        guest
        for guest in arrival_batch
        if _direction(guest) == "Arrival" and _movement_date(guest) == arrival_date
    ]
    departures = [
        guest
        for guest in departure_batch
        if _direction(guest) == "Departure"
        and _movement_date(guest) == departure_date
    ]
    return arrivals + departures


def _render_daily_planner_history(client_code: str, timezone: ZoneInfo) -> None:
    try:
        dates = list_daily_planner_history_dates(client_code)
        if not dates:
            st.info("No saved Daily Planner dates are available.")
            return
        business_date = st.selectbox("Saved business date", dates, format_func=date.isoformat)
        snapshot = load_daily_planner_history(client_code, business_date)
        workbook = build_daily_planner_excel(
            business_date, snapshot["figures"], snapshot["arrivals"],
            snapshot["departures"], snapshot["celebrations"],
        )
    except DailyPlannerExportError as exc:
        st.warning(str(exc))
        return
    except Exception:
        st.error("Daily Planner history could not be loaded. Please try again.")
        return

    cutoff = datetime.fromisoformat(snapshot["synced_at"]).astimezone(timezone)
    st.caption(f"Reconstructed from the last saved snapshot | {cutoff:%d %b %Y %H:%M %Z}")
    st.download_button(
        "Download historical Excel",
        data=workbook,
        file_name=f"daily_planner_{business_date:%Y%m%d}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        on_click="ignore",
    )

    columns = {
        "figures": ("metric", "in_house", "less_departure", "plus_arrivals", "exp_in_house"),
        "arrivals": ("room_no", "guest_name", "rooms", "passengers", "transport_flight", "transport_code"),
        "departures": ("room_no", "guest_name", "rooms", "passengers", "transport_flight", "transport_code"),
        "celebrations": ("room_no", "guest_name", "celebration", "remarks"),
    }
    for section, fields in columns.items():
        st.subheader(section.capitalize())
        rows = snapshot[section]
        if rows:
            st.dataframe([{field: row.get(field) for field in fields} for row in rows], hide_index=True)
        else:
            st.caption("No entries for this date.")


def render() -> None:
    from modules.guest_transportation.workspace import render as dispatch
    board = st.container()
    if not st.toggle("Use active property’s original Daily Planner", key="original_planner"):
        with board:
            dispatch(get_active_client_code())
        return
    client_code = get_active_client_code()
    config = load_client_config(client_code)
    client = config.get("client", {})
    hotel_name = str(client.get("name") or "Property")
    timezone = ZoneInfo(str(client.get("timezone") or "UTC"))
    property_today = datetime.now(timezone).date()

    st.markdown("# Guest Transportation")
    st.caption(
        f"Daily transfer planning and operational control · {hotel_name} · "
        "Fictitious reservations · Session-based operational notes"
    )

    view = st.radio("Daily Planner", ("Current", "History"), horizontal=True)
    if view == "History":
        _render_daily_planner_history(client_code, timezone)
        return

    business_date = st.date_input(
        "Business date",
        value=property_today,
        key=f"daily_planner_business_date_{client_code}",
    )

    try:
        transport_guests = _load_selected_transportation_guests(
            client_code,
            business_date,
            business_date,
        )
    except Exception as exc:
        st.error(f"Transportation data could not be loaded: {exc}")
        return

    _render_operational_board(transport_guests, client_code, hotel_name, business_date)
    arrival_tab, departure_tab = st.tabs(["Arrival transfers", "Departure transfers"])
    with arrival_tab:
        _render_direction_workflow(transport_guests, client_code, "Arrival")
    with departure_tab:
        _render_direction_workflow(transport_guests, client_code, "Departure")
