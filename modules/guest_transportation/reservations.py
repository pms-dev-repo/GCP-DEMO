from datetime import datetime, time

import streamlit as st

from services.dispatch import CLOSED, FLOW, MIN, message
from services.reservation_dispatch import DIRECTIONS


@st.dialog("Transportation assignment", width="large")
def assignment(m, guest, kind, ctx, existing=None):
    stay = guest["stay"]
    day = stay[DIRECTIONS[kind]]
    pickup = kind == "Pickup"
    r = existing or {}
    t = r.get("transport", {})
    st.markdown(f"#### {kind} · {guest['full_name']} · {guest['confirmation_number']}")
    st.caption(
        f"{day} · Room {guest['room']} · {stay['adults']} adults · {stay['children']} children · {guest['vip_code']}"
    )
    a, b, c = st.columns(3)
    routes = {route[0]: route for route in m.routes}
    airport = a.selectbox(
        "Airport", list(routes), list(routes).index(t.get("station", "JFK"))
    )
    _, prefix, carrier, city = routes[airport]
    airline = b.text_input("Airline", t.get("carrier", carrier), max_chars=60)
    number = c.text_input(
        "Flight number",
        t.get("transport_number", ""),
        placeholder=prefix + "100",
        max_chars=12,
    )
    a.caption(f"Local reference · {prefix} · {carrier} · {city}")
    scheduled = b.time_input(
        "Flight arrival time" if pickup else "Flight departure time",
        m.flight(r)["scheduled"].time()
        if r
        else time(10, 30)
        if pickup
        else time(18, 30),
        step=60,
    )
    if not scheduled:
        st.warning("Enter a flight time.")
        return
    offset = 45
    if not pickup:
        with st.expander("Travel and airport buffers · simulated"):
            travel = st.number_input(
                "Travel minutes", 0, 300, 45 if airport == "LGA" else 60
            )
            buffer = st.number_input("Airport buffer minutes", 0, 360, 180)
            offset = -travel - buffer
    suggestion = datetime.combine(day, scheduled) + offset * MIN
    clock = c.time_input("Pickup time", r.get("start", suggestion).time(), step=60)
    st.caption(
        f"Suggested pickup · {suggestion:%b %d %H:%M} · Demo estimate only. Pickup must be on {day}."
    )
    a, b, c = st.columns(3)
    hotel, terminal = "GCP Hotel", airport + " Airport"
    location = a.text_input(
        "Pickup location",
        r.get("location", terminal if pickup else hotel),
        max_chars=80,
    )
    destination = b.text_input(
        "Destination", r.get("destination", hotel if pickup else terminal), max_chars=80
    )
    types = ["Private Transfer", "Shared Transfer", "Chauffeur"]
    style = c.selectbox(
        "Transportation type", types, types.index(r.get("type", types[0]))
    )
    pax = a.number_input(
        "Passengers", 1, 100, r.get("pax", stay["adults"] + stay["children"])
    )
    bags = b.number_input("Luggage", 0, 100, r.get("bags", pax))
    minutes = c.number_input("Duration (minutes)", 10, 480, r.get("minutes", 80))
    cars, drivers = ["", *m.cars], ["", *m.drivers]
    car = a.selectbox(
        "Vehicle",
        cars,
        cars.index(r.get("car", "")),
        format_func=lambda k: m.cars[k][0] if k else "Unassigned",
    )
    driver = b.selectbox(
        "Driver",
        drivers,
        drivers.index(r.get("driver", "")),
        format_func=lambda k: k or "Unassigned",
    )
    providers = ["Automatic by vehicle", *m.providers]
    provider = c.selectbox(
        "Provider", providers, providers.index(r.get("provider") or providers[0])
    )
    price = a.number_input(
        "Transfer price (USD)",
        0.0,
        100000.0,
        float(r.get("usd", 180 if pickup else 150)),
    )
    notes = st.text_area(
        "Special / meeting instructions",
        r.get(
            "notes",
            "Meet at arrivals with name board."
            if pickup
            else "Meet in the hotel lobby.",
        ),
        max_chars=300,
    )
    if not clock:
        st.warning("Enter a pickup time.")
        return
    draft = m.draft(
        guest,
        kind,
        scheduled,
        airport,
        airline,
        number,
        start=datetime.combine(day, clock),
        location=location,
        destination=destination,
        type=style,
        car=car,
        driver=driver,
        pax=pax,
        bags=bags,
        minutes=minutes,
        provider="" if provider == providers[0] else provider,
        usd=price,
        notes=notes,
    )
    draft["id"] = r.get("id", "")
    error = m.problem(draft, car, driver, draft["start"])
    if error:
        st.warning(error)
        pair = next(
            (
                (v, d)
                for v in m.cars
                for d in m.drivers
                if not m.problem(draft, v, d, draft["start"])
            ),
            None,
        )
        if pair:
            st.info(f"Available alternative · {m.cars[pair[0]][0]} with {pair[1]}")
    if st.checkbox("Preview Confirmation"):
        st.text(message(m, draft, "Transportation Confirmation"))
    a, b = st.columns(2)
    if a.button("Save " + kind, type="primary", disabled=bool(error)):
        try:
            saved = m.save(draft, existing)
        except ValueError as exc:
            st.error(str(exc))
        else:
            ctx.update(focus=saved["id"], filters={})
            st.rerun()
    if b.button("Cancel"):
        st.rerun()


def reservations(m, day, kind, ctx):
    from .workspace import approve, communications, summary, table

    a, b, c, d = st.columns([2, 1, 1, 1])
    search = a.text_input("Guest, confirmation or room")
    vip = b.selectbox("VIP status", ["All", "VIP", "Non-VIP"])
    status = c.selectbox(
        kind + " status", ["All", "Not Assigned", "Not Required", *FLOW, *CLOSED]
    )
    category = d.selectbox("Party type", ["All", "Families", "Groups"])
    guests = m.guests(day, kind, search, vip, status)
    if category == "Families":
        guests = [g for g in guests if g["stay"]["children"]]
    elif category == "Groups":
        guests = [g for g in guests if g["market_code"] == "GROUP"]
    if not guests:
        st.info("No matching reservations. Change the operational date or filters.")
        return

    def party(g):
        stay = g["stay"]
        size = stay["adults"] + stay["children"]
        if stay["children"]:
            return f"Family of {size}"
        if g["market_code"] == "GROUP":
            return f"Group of {size}"
        return "Solo" if size == 1 else f"Party of {size}"

    rows = []
    for g in guests:
        stay = g["stay"]
        rows.append(
            {
                "Confirmation": g["confirmation_number"],
                "Guest": g["full_name"],
                "Room": g["room"],
                "VIP": g["vip_code"],
                "Party": party(g),
                kind: m.status(g, kind),
                "Guests": stay["adults"] + stay["children"],
                "Room type": g["room_type"],
                "Arrival": stay["arrival_date"],
                "Departure": stay["departure_date"],
                "Adults": stay["adults"],
                "Children": stay["children"],
                "Reservation": g["reservation_status"],
            }
        )
    table(rows)
    choices = {g["id"]: g for g in guests}
    selected = st.selectbox(
        "Reservation",
        list(choices),
        format_func=lambda k: (
            f"{choices[k]['full_name']} · {choices[k]['confirmation_number']} · {party(choices[k])} · {choices[k]['vip_code'] or 'Standard'} · {m.status(choices[k], kind)}"
        ),
    )
    g = choices[selected]
    r = m.latest(g, kind)
    a, b = st.columns(2)
    if not r or r["status"] == "Cancelled":
        if a.button("Assign " + kind, type="primary"):
            assignment(m, g, kind, ctx)
        if b.button(
            "Mark as Not Required", disabled=m.status(g, kind) == "Not Required"
        ):
            m.decline(g, kind)
            st.rerun()
    elif r["status"] in ("Assigned", "Confirmed"):
        if a.button("Edit " + kind):
            assignment(m, g, kind, ctx, r)
        if b.button("Cancel " + kind):
            approve("Cancel " + r["id"] + "?", lambda: m.transition(r, "Cancelled"))
    if r:
        table([summary(m, r)])
        communications(m, r)
