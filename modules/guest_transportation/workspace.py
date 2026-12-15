from datetime import datetime, timedelta
from uuid import uuid4

import altair as alt
import streamlit as st

from services.demo import store
from services.dispatch import MockProvider, now, end, MIN, FLOW, CLOSED, PENDING

VIEWS = [
    "Overview",
    "Transportation Planner",
    "Timeline",
    "Flight Monitoring",
    "Fleet",
    "Reports",
]
SCENARIOS = {
    "A · VIP Arrival": (
        1,
        "T110",
        "Assign the S-Class and Leo Hayes, confirm and preview the guest message.",
    ),
    "B · Flight Delay": (
        3,
        "T112",
        "Review the 70-minute delay, approve the new pickup and notify guest and driver.",
    ),
    "C · Vehicle Scheduling Conflict": (
        1,
        "T110",
        "BMW is booked for T112. Review the alternative and save.",
    ),
    "D · Family Transportation": (
        1,
        "T111",
        "Check four seats and six bags. Assign the Escalade and confirm.",
    ),
    "E · Daily Operations": (
        0,
        "T106",
        "Open T106, start and complete the trip. Review Overview and download the manifest in Reports.",
    ),
}


@st.dialog("Confirm demo action")
def approve(label, action):
    st.write(label)
    if st.button("Confirm", type="primary"):
        try:
            action()
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.rerun()


def table(rows):
    if rows:
        st.dataframe(
            rows, hide_index=True, width="stretch", height=min(360, 38 + 35 * len(rows))
        )
    else:
        st.info("No matching services.")


def summary(m, r):
    t = r["transport"]
    return {
        "Time": r["start"].strftime("%H:%M"),
        "ID": r["id"],
        "Guest": r["full_name"],
        "VIP": r["vip_code"],
        "Service": r["kind"],
        "Airport": t["station"],
        "Flight": t["transport_number"],
        "Status": r["status"],
        "Vehicle": r["car"],
        "Driver": r["driver"],
        "Provider": m.provider(r),
        "Guests": r["pax"],
        "Bags": r["bags"],
        "Confirmation": r["confirmation_number"],
        "Date": str(r["day"]),
        "Movement": r["movement"],
        "Instructions": r["notes"],
    }


def alerts(m, rows):
    for r in rows:
        f = m.flight(r)
        if r["status"] not in CLOSED and (f["changed"] or f["shift"]):
            st.warning(
                f"{r['transport']['transport_number']} · {f['status']} · {r['id']} · {r['full_name']} · Pickup {r['start']:%H:%M}"
            )


def overview(m, day, rows):
    metrics = m.metrics(day)
    for group in (list(metrics)[:5], list(metrics)[5:]):
        for col, label in zip(st.columns(5), group):
            col.metric(label, metrics[label], border=True)
    st.progress(
        metrics["Completed Services"] / max(1, metrics["Total Transportation Services"])
    )
    st.caption(
        f"Completion across active and completed services · Assigned includes confirmed · {len(rows)-metrics['Total Transportation Services']} cancelled"
    )
    left, right = st.columns([2, 1])
    with left:
        st.subheader("Next to dispatch")
        table(
            [
                {
                    k: v
                    for k, v in summary(m, r).items()
                    if k in ("Time", "ID", "Guest", "Airport", "Status")
                }
                for r in rows
                if r["status"] in (PENDING, "Assigned", "Confirmed")
            ][:6]
        )
    with right:
        st.subheader("Operational alerts")
        if metrics[PENDING]:
            st.info(f"{metrics[PENDING]} services need a driver and vehicle.")
        alerts(m, rows)


def filtered(m, day, ctx):
    filters = ctx.setdefault("filters", {})
    with st.expander("Planner & report filters", expanded=any(filters.values())):
        cols = st.columns(4)
        for i, (key, label, options) in enumerate(
            [
                ("kind", "Service", ["Pickup", "Drop-off"]),
                ("station", "Airport", ["JFK", "EWR", "LGA"]),
                ("transport_number", "Flight", list(m.flights)),
                ("car", "Vehicle", list(m.cars)),
                ("driver", "Driver", m.drivers),
                ("provider", "Provider", m.providers + ["Unassigned"]),
                ("status", "Status", [PENDING, *FLOW, *CLOSED]),
                ("vip_code", "VIP guests", ["VIP"]),
            ]
        ):
            filters[key] = cols[i % 4].multiselect(
                label, options, default=filters.get(key, []), key=ctx["key"] + key
            )
    return m.select(day, **filters)


def choose(rows, ctx):
    ids = {r["id"]: r for r in rows}
    focus = ctx.get("focus")
    selected = st.selectbox(
        "Review service",
        list(ids),
        index=list(ids).index(focus) if focus in ids else 0,
        format_func=lambda k: f"{k}   ·   {ids[k]['start']:%H:%M}   ·   {ids[k]['full_name']}   ·   {ids[k]['transport']['transport_number']}",
        key=ctx["key"] + "review",
    )
    ctx["focus"] = selected
    return ids[selected]


def planner(m, rows, ctx):
    if not rows:
        return table([])
    with st.expander(
        f"Daily manifest · {len(rows)} services", expanded=not ctx.get("scenario")
    ):
        table([summary(m, r) for r in rows])
    r = choose(rows, ctx)
    t = r["transport"]
    with st.container(border=True):
        st.markdown(
            f"#### {r['full_name']}  ·  {r['confirmation_number']}  {r['vip_code']}"
        )
        st.caption(
            "OPERA Transportation Functionality · simulated reservation view · read only"
        )
        st.write(
            f"{r['movement']} · {r['day']} · Airport transfer required · {t['station']} · {t['transport_number']} · {t['eta']} · {t['opera_notes']}"
        )
        st.caption(
            f"Stay {r['stay']['arrival_date']} – {r['stay']['departure_date']} · {t['source_type']} · Carrier {t['carrier']}"
        )
    alerts(m, [r])
    status = r["status"]
    st.markdown(f"#### GCP dispatch · {status}")
    st.caption(
        f"{r['pax']} passengers · {r['bags']} bags · {r['minutes']} min · {m.provider(r)} · USD {r['usd']}"
    )
    dirty = False
    if status in (PENDING, "Assigned", "Confirmed"):
        a, b, c = st.columns([2, 1, 1])
        conflict = (
            ctx.get("scenario", "").startswith("C")
            and r["id"] == "T110"
            and not r["car"]
        )
        cars = ["", *m.cars]
        drivers = ["", *m.drivers]
        key = ctx["key"] + r["id"] + str(r["start"])
        car = a.selectbox(
            "Assign vehicle",
            cars,
            cars.index("GCP-003" if conflict else r["car"]),
            format_func=lambda k: f"{k} · {m.cars[k][0]}" if k else "Unassigned",
            key=key + "v",
        )
        driver = b.selectbox(
            "Assign driver",
            drivers,
            drivers.index(m.drivers[6] if conflict else r["driver"]),
            format_func=lambda x: x or "Unassigned",
            key=key + "d",
        )
        clock = c.time_input("Pickup time", r["start"].time(), step=60, key=key + "t")
        notes = st.text_area(
            "Meeting instructions", r["notes"], max_chars=300, key=key + "n"
        )
        start = datetime.combine(r["day"], clock or r["start"].time())
        error = m.problem(r, car, driver, start) if clock else "Enter pickup time."
        dirty = (car, driver, start, notes) != (
            r["car"],
            r["driver"],
            r["start"],
            r["notes"],
        ) or not clock
        if error:
            st.warning(error)
            pair = next(
                (
                    (v, d)
                    for v in m.cars
                    for d in m.drivers
                    if not m.problem(r, v, d, start)
                ),
                None,
            )
            if pair:
                st.info(f"Available alternative · {pair[0]} with {pair[1]}")
                st.button(
                    "Use alternative",
                    on_click=st.session_state.update,
                    args=({key + "v": pair[0], key + "d": pair[1]},),
                )
        if st.button("Save dispatch", disabled=bool(error) or not dirty):
            approve(
                "Save GCP changes? Assigned trips require confirmation after edits.",
                lambda: m.update(r, car, driver, start, notes),
            )
    else:
        st.write(f"{r['car']} · {r['driver']} · {r['start']:%H:%M}")
        st.text(r["notes"])
    a, b = st.columns(2)
    if status in FLOW:
        label = {
            "Assigned": "Confirm transportation",
            "Confirmed": "Start transportation",
            "In Progress": "Complete transportation",
        }[status]
        if a.button(label, type="primary", disabled=dirty):
            approve(label + " · " + r["id"], lambda: m.transition(r, FLOW[status]))
    if status in (PENDING, "Assigned", "Confirmed") and b.button(
        "Cancel transportation"
    ):
        approve("Cancel " + r["id"] + " in GCP?", lambda: m.transition(r, "Cancelled"))
    if not dirty:
        communications(m, r)


def timeline(m, day, rows):
    st.caption(
        "New York · Blank intervals are available unless the vehicle is out of service. Hover for trip details."
    )
    values = []
    for r in rows:
        if not r["car"] or r["status"] == "Cancelled":
            continue
        mark = (
            "Conflict"
            if m.problem(r, r["car"], r["driver"], r["start"])
            else (
                "Completed"
                if r["status"] == "Completed"
                else "Delayed" if m.flight(r)["status"] == "Delayed" else r["kind"]
            )
        )
        values.append(
            dict(
                summary(m, r),
                Lane=m.cars[r["car"]][0],
                Indicator=mark,
                Start=r["start"].hour + r["start"].minute / 60,
                Stop=end(r).hour + end(r).minute / 60,
                Until=end(r).strftime("%H:%M"),
                Minutes=r["minutes"],
            )
        )
    if values:
        chart = (
            alt.Chart(alt.Data(values=values))
            .mark_bar(cornerRadius=4, height=32)
            .encode(
                x=alt.X(
                    "Start:Q", scale=alt.Scale(domain=[0, 24]), title="Hour of day"
                ),
                x2="Stop:Q",
                y=alt.Y(
                    "Lane:N",
                    title=None,
                    axis=alt.Axis(labelLimit=220),
                    scale=alt.Scale(domain=[v[0] for v in m.cars.values()]),
                ),
                color=alt.Color(
                    "Indicator:N",
                    legend=alt.Legend(orient="top"),
                    scale=alt.Scale(
                        domain=[
                            "Pickup",
                            "Drop-off",
                            "Delayed",
                            "Completed",
                            "Conflict",
                        ],
                        range=["#19335a", "#b18523", "#d66016", "#237668", "#c12845"],
                    ),
                ),
                tooltip=[
                    k + ":N"
                    for k in "ID Time Until Minutes Service Airport Flight Guest Driver Status".split()
                ],
            )
        )
        st.altair_chart(chart.properties(height=380), width="stretch")
    table(list(m.fleet(day)))


def communications(m, r):
    from services.dispatch import message, send

    with st.expander("Guest communications · demo only"):
        channel = st.radio(
            "Preview", ["SMS", "Email", "Transportation Confirmation"], horizontal=True
        )
        if channel != "SMS":
            st.markdown("#### GCP Hotel · Airport transfer")
        st.text(message(m, r, channel))
        driver = st.checkbox(
            "Also notify driver by simulated SMS",
            disabled=not r["driver"],
            key="notify" + r["id"],
        )
        if driver and r["driver"]:
            st.text(message(m, r, "SMS"))
        if st.button("Simulate send"):
            approve(
                "Record demo notification? Nothing will be sent.",
                lambda: send(m, r, channel, driver),
            )
        if m.messages:
            table(m.messages)


def flights(m, rows, ctx):
    from services.dispatch import simulate, proposal

    st.caption(
        "Simulated · JFK John F. Kennedy International · EWR Newark Liberty International · LGA LaGuardia · Local airport times in New York"
    )
    board = []
    for r in rows:
        f = m.flight(r)
        eta = (f["scheduled"] + MIN * f["shift"]).strftime("%H:%M")
        board.append(
            dict(
                Service=r["id"],
                Flight=r["transport"]["transport_number"],
                Status=f["status"],
                Airline=f["airline"],
                Origin=f["origin"],
                Destination=f["destination"],
                Scheduled=f["scheduled"].strftime("%H:%M"),
                Estimated="—" if f["status"] == "Cancelled" else eta,
                Actual=eta if f["status"] == "Landed" else "—",
            )
        )
    with st.expander("Flight board", expanded=not ctx.get("scenario")):
        table(board)
    if not rows:
        return
    r = choose(rows, ctx)
    f = m.flight(r)
    st.write(
        f"{f['origin']} → {f['destination']} · {f['status']} · {f['shift']:+} minutes"
    )
    for col, label, status in zip(
        st.columns(5),
        [
            "Delay +70 min",
            "Early −25 min",
            "Landing",
            "Cancellation",
            "Restore original",
        ],
        ["Delayed", "Early", "Landed", "Cancelled", "Restore"],
    ):
        col.button(label, on_click=simulate, args=(f, status))
    alerts(m, [r])
    start = proposal(m, r)
    if f["status"] == "Cancelled":
        st.info(
            "Review cancellation in Transportation Planner. Dispatch time is unchanged."
        )
    elif (
        (f["changed"] or f["shift"])
        and start != r["start"]
        and r["status"] not in (*CLOSED, "In Progress")
    ):
        st.write(
            f"Proposed pickup · {r['start']:%H:%M} → {start:%H:%M} · Original flight buffer"
        )
        error = m.problem(r, r["car"], r["driver"], start)
        if error:
            st.warning(error + " Review in Planner.")
        if st.button("Review reschedule", disabled=bool(error)):
            approve(
                f"Move {r['id']} to {start:%H:%M}? Reconfirm assigned trips in Planner.",
                lambda: m.update(r, r["car"], r["driver"], start, r["notes"]),
            )
    communications(m, r)


def launch(ctx, m, name):
    from services.dispatch import simulate

    view, focus, _ = SCENARIOS[name]
    ctx.update(key=uuid4().hex, scenario=name, focus=focus, filters={})
    st.session_state[ctx["key"] + "view"] = VIEWS[view]
    if view == 3:
        simulate(m.flight(m.rows[focus]), "Delayed")


def render(code):
    from modules.guest_transportation.reports import reports

    data = store(code)
    if "dispatch" not in data:
        data["dispatch"] = dict(model=MockProvider(), key=uuid4().hex)
    ctx = data["dispatch"]
    m, key = ctx["model"], ctx["key"]
    st.title("Guest Transportation")
    st.caption(
        "GCP HOTEL   /   NEW YORK    ·    Connected Transportation Management for Hotels    ·    Standalone demo"
    )
    a, b, c, d, e, g = st.columns([2, 1, 1, 1, 2, 1.5], vertical_alignment="center")
    datekey = key + "date"
    day = (
        a.date_input(
            "Operational date", m.day, key=datekey, label_visibility="collapsed"
        )
        or m.day
    )
    for col, label, value in [
        (b, "← Previous", day - timedelta(days=1)),
        (c, "Today", now().date()),
        (d, "Next →", day + timedelta(days=1)),
    ]:
        col.button(
            label,
            on_click=st.session_state.__setitem__,
            args=(datekey, value),
            width="stretch",
        )
    with e.popover("Demo Scenarios", width="stretch"):
        st.caption(
            "Uses current session. Reset Demo for the original starting conditions."
        )
        for name in SCENARIOS:
            st.button(name, on_click=launch, args=(ctx, m, name))
    if g.button("Reset Demo", width="stretch"):
        approve(
            "Restore GCP Hotel transfers and clear dispatch histories in this session?",
            lambda: data.pop("dispatch"),
        )
    latest = m.log[0]
    with st.expander(
        f"OPERA Cloud · Simulated   /   Transportation Functionality   /   Last sync {latest['New York']}"
    ):
        st.caption(
            "GCP Hotel · America/New_York · Read only. Assignments, times, rates, statuses and messages remain in GCP."
        )
        st.button("Sync with OPERA", on_click=m.sync)
        table(m.log)
    if ctx.get("scenario"):
        st.info(ctx["scenario"] + "   ·   " + SCENARIOS[ctx["scenario"]][2])
        st.button("End scenario", on_click=ctx.pop, args=("scenario",))
    view = st.radio(
        "Workspace",
        VIEWS,
        horizontal=True,
        key=key + "view",
        label_visibility="collapsed",
    )
    rows = m.select(day)
    st.markdown(f"### {view}   ·   {day:%a, %b %d}")
    if view == VIEWS[0]:
        overview(m, day, rows)
    elif view == VIEWS[1]:
        planner(m, filtered(m, day, ctx), ctx)
    elif view == VIEWS[2]:
        timeline(m, day, rows)
    elif view == VIEWS[3]:
        flights(m, rows, ctx)
    elif view == VIEWS[4]:
        table(list(m.fleet(day)))
    else:
        reports(m, day, filtered(m, day, ctx))
