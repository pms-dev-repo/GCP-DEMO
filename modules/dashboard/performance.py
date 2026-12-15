"""Read-only presentation of the hotel scenario."""

import streamlit as st
from services import demo_dashboard as d
from services.demo import figures, store, today
from services.guest_transportation_service import load_transportation_guests

COLORS = ["#343a50", "#167f80", "#ca8840", "#8995c2"]


def usd(n):
    return f"${n:,}"


def signed(n, value):
    color = "#087564" if n >= 0 else "#b34348"
    return f'<b style="color:{color}">{"+" if n>=0 else "−"}{value}</b>'


def cards(title, items):
    cells = "".join(
        f'<div class="hp-cell">{label}<strong>{value}</strong>{delta}</div>'
        for label, value, delta in items
    )
    st.html(f'<div class="hp-title">{title}</div><div class="hp-grid">{cells}</div>')


def plain(title, labels, values):
    cards(title, [(k, v, "") for k, v in zip(labels, values)])


def bars(rows):
    peak = max(v for _, v, _ in rows)
    return "".join(
        f'<div class="hp-row">{label}<b>{usd(v)}</b></div>'
        f'<div class="hp-track"><div style="background:{color};width:{100*d.ratio(v,peak)}%;height:100%"></div></div>'
        for label, v, color in rows
    )


def render(anchor, code, guests):
    st.html("""<style>
    .hp-title{font-size:18px;font-weight:700;color:#343a50;margin-bottom:9px}
    .hp-grid,.hp-panels{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,175px),1fr));gap:12px}
    .hp-panels{grid-template-columns:repeat(auto-fit,minmax(min(100%,365px),1fr))}
    .hp-cell,.hp-box{background:white;border:1px solid #e1e4ec;border-radius:14px;padding:14px 17px;color:#536078;font-size:14px;font-variant-numeric:tabular-nums}
    .hp-cell strong{display:block;color:#252c42;font-size:clamp(16px,10cqw,26px);letter-spacing:-.4px}
    .hp-cell{container-type:inline-size}
    .hp-row,.hp-ring{display:flex;align-items:center;justify-content:space-between;gap:10px;flex-wrap:wrap}
    .hp-track{height:9px;background:#eff1f6;border-radius:8px;overflow:hidden;margin:4px 0 12px}
    .hp-ring{justify-content:space-evenly}
    .hp-ring .hp-row{margin:10px 0}
    .hp-donut,.hp-center{display:grid;place-items:center;border-radius:50%;width:162px;height:162px}
    .hp-center{background:white;width:122px;height:122px;text-align:center;color:#343a50}
    </style>""")
    period = st.segmented_control(
        "Revenue period",
        d.PERIODS,
        default="Today",
        required=True,
        label_visibility="collapsed",
    )
    start, end, s, p, ly = d.report(anchor, period, code)
    comparison = "previous day" if period in d.PERIODS[:2] else "same period last year"
    dates = (f"{start:%b %d} – " if start != end else "") + f"{end:%b %d, %Y}"
    st.caption(f"{dates}  ·  USD  ·  Percentage change vs. {comparison}")
    items = []
    for label, k in zip(
        ["Total Revenue", "Occupancy", "ADR", "RevPAR"],
        ["total", "occupancy", "adr", "revpar"],
    ):
        v = s[k]
        change = 100 * d.ratio(v - p[k], p[k])
        items.append(
            (
                label,
                f"{v:.1f}%" if k == "occupancy" else f"${v:,.2f}",
                signed(change, f"{abs(change):.1f}%") if p[k] else "—",
            )
        )
    cards("Hotel Performance", items)
    plain(
        "Revenue Overview",
        ["Room Revenue", "F&B Revenue", "Other Revenue", "Total Revenue"],
        map(usd, [s["rooms"], s["food"], s["spa"] + s["other"], s["total"]]),
    )
    chart = bars(
        [
            ("Actual Revenue", s["total"], COLORS[0]),
            ("Budget Revenue", s["budget"], COLORS[2]),
            ("Last Year Revenue", ly["total"], COLORS[3]),
        ]
    )
    variance = signed(s["variance"], usd(abs(s["variance"])))
    stops, legend, offset = [], "", 0
    for k, name, color in zip(
        d.DEPARTMENTS, ["Rooms", "Food & Beverage", "Spa & Wellness", "Other"], COLORS
    ):
        finish = offset + 100 * d.ratio(s[k], s["total"])
        stops.append(f"{color} {offset}% {finish}%")
        offset = finish
        legend += f'<div class="hp-row"><span><span style="color:{color}">●</span> {name}</span><b>{usd(s[k])}</b></div>'
    st.html(
        f"""<div class="hp-panels"><div class="hp-box"><div class="hp-title">Revenue Performance</div>{chart}
    <div class="hp-row"><span>Budget Variance {variance}</span><span>Budget Achievement <b>{s['achievement']:.1f}%</b></span></div></div>
    <div class="hp-box"><div class="hp-title">Revenue Breakdown</div><div class="hp-ring">
    <div class="hp-donut" style="background:conic-gradient({','.join(stops)})"><div class="hp-center"><span>Total<br><b>{usd(s['total'])}</b></span></div></div>
    <div>{legend}</div></div></div></div>"""
    )
    st.caption("Other Revenue includes Spa & Wellness and Other.")
    forecast, operations = st.tabs(["Revenue Forecast", "Operations"])
    with forecast:
        rows = d.forecast(anchor, code)
        f = d.summarize(rows)
        plain(
            "Seven days · Simulated on-the-books data",
            ["Projected Room Revenue", "Forecast Occupancy", "Forecast ADR"],
            [usd(f["rooms"]), f"{f['occupancy']:.1f}%", f"${f['adr']:,.2f}"],
        )
        chart = bars(
            [
                (
                    f"{r['day']:%a, %b %d} · {100*d.ratio(r['sold'],d.DATA['rooms']):.1f}% · ${d.ratio(r['rooms'],r['sold']):.2f}",
                    r["rooms"],
                    COLORS[1],
                )
                for r in rows
            ]
        )
        st.html(
            f'<div class="hp-box"><div class="hp-title">Daily projected room revenue</div>Day · Occupancy · ADR{chart}</div>'
        )
    with operations:
        day = today(code)
        st.caption(
            f"Module sample · {day:%b %d, %Y} · In House Rooms uses the hotel business date."
        )
        rooms = figures(code)[0]
        plain(
            "Front Office Overview",
            ["Arrivals", "Departures", "In House Rooms", "VIP Guests"],
            [
                rooms["plus_arrivals"],
                rooms["less_departure"],
                d.daily(anchor, anchor, code)["sold"],
                sum(
                    bool(g.get("vip_code"))
                    for g in guests
                    if g["reservation_status"] != "Cancelled"
                ),
            ],
        )
        actions = [r["Action"] for r in store(code).get("history", [])]
        plain(
            "Guest Communications",
            ["Letters Sent", "SMS Sent", "Folios Sent"],
            [
                sum(
                    a in ("Email", "Batch email", "Confirmation email") for a in actions
                ),
                sum(a.startswith("SMS (") for a in actions),
                actions.count("Folio email"),
            ],
        )
        st.caption("Simulated sends in this property session.")
        trips = [
            g
            for g in load_transportation_guests(code)
            if g["transport"]["transportation_required"]
        ]
        plain(
            "Guest Transportation",
            ["Arrival Transfers", "Departure Transfers", "Pending Transfers"],
            [
                sum(g["movement"] == "Arrival" for g in trips),
                sum(g["movement"] == "Departure" for g in trips),
                sum(
                    not g["transport_assignment"].get("notes", "").strip()
                    for g in trips
                ),
            ],
        )
        st.caption("Pending counts required transfers without operational notes.")
