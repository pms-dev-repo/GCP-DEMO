"""Reservation-based dispatch board and inline controls."""

from pathlib import Path

import streamlit as st

from services.dispatch import CLOSED, end
from services.reservation_dispatch import DIRECTIONS

from .reservations import assignment

COLORS = {
    "Pickup": "#193b72",
    "Drop-off": "#946509",
    "Completed": "#227363",
    "In Progress": "#00688c",
    "Delayed": "#ad470a",
    "Requires Attention": "#af2241",
}

_board = st.components.v2.component(
    "gcp_transportation_board",
    html='<div class="board"></div>',
    css=Path(__file__).with_suffix(".css").read_text("utf-8"),
    js=Path(__file__).with_suffix(".js").read_text("utf-8"),
)


def trip_block(m, r):
    flight = m.flight(r)
    status = r["status"]
    mark = r["kind"]
    if status in ("Completed", "In Progress"):
        mark = status
    elif not r["car"] or not r["driver"] or flight["status"] == "Cancelled":
        mark = "Requires Attention"
        status += " · " + (
            "No vehicle"
            if not r["car"]
            else "No driver"
            if not r["driver"]
            else "Flight cancelled"
        )
    elif flight["status"] == "Delayed":
        mark = "Delayed"
        status += " · Delayed"
    start = r["start"].hour * 60 + r["start"].minute
    t = r["transport"]
    return {
        "id": r["id"],
        "name": r["full_name"],
        "car": r["car"],
        "mark": mark,
        "start": start,
        "end": start + r["minutes"],
        "status": status,
        "route": f"{r['start']:%H:%M} {r['kind']} · {t['station']} {t['transport_number']}",
        "title": f"{r['full_name']} · {r['id']} · {r['driver'] or 'No driver'} · {r['start']:%H:%M}–{end(r):%H:%M} · {r['minutes']} min",
    }


def cards(m, day):
    st.html("""
    <style>
    .st-key-dispatch_metrics [data-testid="stMetric"] {padding: 8px 10px; border:1px solid #dce3ec; border-radius:9px; background:white; box-sizing:border-box}
    .st-key-dispatch_metrics [data-testid="stMetricValue"] {font-size: 1.45rem}
    </style>
    """)
    stats = m.dashboard(day)
    items = {
        "Transfers": stats["Total Transfers"],
        "Pickups Assigned": stats["Pickups Assigned"],
        "Drop-offs Assigned": stats["Drop-offs Assigned"],
        "In Progress": stats["In Progress"],
        "Completed": stats["Completed Transfers"],
        "Needs dispatch": sum(
            r["status"] not in CLOSED and not (r["car"] and r["driver"])
            for r in m.select(day)
        ),
    }
    for col, (label, value) in zip(st.columns(len(items)), items.items()):
        col.metric(label, value)


def action_for(row):
    if not row or row["status"] == "Cancelled":
        return "Assign"
    if row["status"] in ("Completed", "In Progress"):
        return "View details"
    if not row["car"]:
        return "Assign Vehicle"
    if not row["driver"]:
        return "Assign Driver"
    return "Edit Transfer"


def movements(m, day, scope):
    for kind in DIRECTIONS:
        if (scope == "Arrivals" and kind != "Pickup") or (
            scope == "Departures" and kind != "Drop-off"
        ):
            continue
        for guest in m.guests(day, kind):
            service = m.latest(guest, kind)
            status = m.status(guest, kind)
            if status == "Cancelled":
                status = "Not Assigned"
            if scope == "Assigned" and status in ("Not Required", "Not Assigned"):
                continue
            if scope in ("Not Required", "Not Assigned") and status != scope:
                continue
            yield (
                guest,
                kind,
                service if status not in ("Not Assigned", "Not Required") else None,
            )


def reservation_row(m, guest, kind, service):
    r = service or {}
    t = r.get("transport", {})
    stay = guest["stay"]
    return {
        "Action": action_for(service) if service else "Assign " + kind,
        "Guest Name": guest["full_name"],
        "Transfer Type": kind,
        "Status": "Not Assigned"
        if m.status(guest, kind) == "Cancelled"
        else m.status(guest, kind),
        "Pickup Time": r["start"].strftime("%H:%M") if service else "",
        "Airport": t.get("station", ""),
        "Flight Number": t.get("transport_number", ""),
        "Passengers": r.get("pax", stay["adults"] + stay["children"]),
        "Vehicle": r.get("car", ""),
        "Driver": r.get("driver", ""),
        "Room Number": guest["room"],
        "Confirmation Number": guest["confirmation_number"],
        "VIP": guest["vip_code"],
    }


@st.dialog("Transfer details")
def details(m, r):
    from .workspace import summary

    for label, value in summary(m, r).items():
        st.text(f"{label}   {value}")
    st.caption("Dispatch is locked for active and completed trips.")


def operational_board(m, day, rows, ctx):
    from .workspace import approve, table

    active = [r for r in rows if r["status"] != "Cancelled"]
    a, b, c = st.columns([2, 1, 1])
    a.markdown(f"**Transportation Timeline  ·  {day:%a, %b %d}**")
    direction = b.selectbox(
        "Service type",
        ["All transfers", *DIRECTIONS],
        label_visibility="collapsed",
        key=ctx["key"] + "trip_filter",
    )
    airport = c.selectbox(
        "Airport filter",
        ["All airports", *[r[0] for r in m.routes]],
        key=ctx["key"] + "airport_filter",
        label_visibility="collapsed",
    )
    visible = [
        r
        for r in active
        if direction in ("All transfers", r["kind"])
        and airport in ("All airports", r["transport"]["station"])
    ]
    lanes = [[key, value[0]] for key, value in m.cars.items()]
    if any(not r["car"] for r in visible):
        lanes.append(["", "Needs vehicle"])

    event = _board(
        data={
            "colors": COLORS,
            "lanes": lanes,
            "trips": [trip_block(m, r) for r in visible],
        },
        key=ctx["key"] + "board",
        on_service_change=lambda: None,
    )
    if not visible:
        st.info("No transfers match these filters.")
    st.caption(
        "Select a trip to review or edit it. The colored line shows scheduled duration."
    )
    with st.expander("Fleet availability and service details"):
        from .workspace import summary

        table([summary(m, r) for r in visible])
        table(list(m.fleet(day)))
    st.markdown("#### Arrivals and Departures")
    scope = (
        st.segmented_control(
            "Reservation filter",
            [
                "All Reservations",
                "Arrivals",
                "Departures",
                "Assigned",
                "Not Assigned",
                "Not Required",
            ],
            default="All Reservations",
            label_visibility="collapsed",
            key=ctx["key"] + "scope",
        )
        or "All Reservations"
    )
    choices = list(movements(m, day, scope))
    selected = next((r for r in visible if r["id"] == event.service), None)
    if selected:
        if action_for(selected) == "View details":
            details(m, selected)
        else:
            guest = next(
                g
                for g in m.guests(day, selected["kind"])
                if g["id"] == selected["reservation_id"]
            )
            assignment(m, guest, selected["kind"], ctx, selected)
    if not choices:
        st.info("No reservations match this filter.")
        return
    st.caption(
        "Select a row to manage a transfer. Cancelled services remain in Planner history."
    )
    panel = st.container()
    data = [reservation_row(m, *entry) for entry in choices]
    result = st.dataframe(
        data,
        hide_index=True,
        width="stretch",
        height=min(425, 38 + 35 * len(data)),
        on_select="rerun",
        selection_mode="single-row",
        key=f"{ctx['key']}-{day}-{scope}-{len(m.log)}",
    )
    idx = result.selection.rows[0] if result.selection.rows else 0
    g, kind, r = choices[idx]
    with panel:
        with st.container(horizontal=True, vertical_alignment="center"):
            st.markdown(f"**{g['full_name']}** · {g['confirmation_number']} · {kind}")
            if not r:
                if st.button("Assign " + kind, type="primary"):
                    assignment(m, g, kind, ctx)
                if st.button(
                    "Mark as Not Required", disabled=m.status(g, kind) == "Not Required"
                ):
                    m.decline(g, kind)
                    st.rerun()
            elif action_for(r) == "View details":
                if st.button("View details"):
                    details(m, r)
            else:
                edit = st.button("Edit Transfer", type="primary")
                vehicle = st.button("Assign Vehicle")
                driver = st.button("Assign Driver")
                if edit or vehicle or driver:
                    assignment(m, g, kind, ctx, r)
                if st.button("Cancel Transfer"):
                    approve(
                        f"Cancel {r['id']} for {g['full_name']}?",
                        lambda: m.transition(r, "Cancelled"),
                    )
