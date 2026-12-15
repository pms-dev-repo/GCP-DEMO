from datetime import timedelta

from services.demo import figures, today


def report_property_code(code, config):
    return code


def load_daily_figures(code):
    return figures(code)


def available_report_years(code):
    year = today(code).year
    return [year, year - 1]


def load_repeat_guest_monthly(code, years):
    return [
        {"calendar_year": year, "calendar_month": month, "repeat_guests": month + 20 + year % 10,
         "new_guests": month + 65, "repeat_nights": month * 2 + 65 + year % 10, "new_nights": month * 3 + 120}
        for year in years
        for month in range(1, 13)
    ]


def load_statistics_manager(code):
    rows = []
    for offset in range(7):
        business_date = today(code) - timedelta(days=offset)
        rooms = figures(code, business_date)[0]
        occupied = rooms["exp_in_house"] - offset
        rows.append({
            "business_date": business_date, "property": code,
            "arrival_rooms": rooms["plus_arrivals"], "departure_rooms": rooms["less_departure"],
            "individual_rooms": occupied - 10, "group_rooms": 10, "no_show_rooms": 1,
            "occupied_rooms": occupied, "occupancy_pct": 100 * occupied / 114,
            "room_revenue": occupied * 420, "fb_revenue": occupied * 75, "other_revenue": 1200,
            "total_revenue": occupied * 495 + 1200, "total_tax": (occupied * 495 + 1200) * .1,
        })
    return rows


def load_room_performance(code):
    return [
        {"room_number": number, "room_type": room, "room_nights": nights, "stay_count": stays}
        for number, room, nights, stays in (("201", "Deluxe", 31, 7), ("202", "Ocean Suite", 18, 4))
    ]
