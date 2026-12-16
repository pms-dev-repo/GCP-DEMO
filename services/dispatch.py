"""Local read model mirroring guest_transportation_service.transport."""

import json
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
MIN = timedelta(minutes=1)
PENDING = "Pending Assignment"
FLOW = {"Assigned": "Confirmed", "Confirmed": "In Progress", "In Progress": "Completed"}
CLOSED = ("Cancelled", "Completed")


def now():
    return datetime.now(NY)


class MockProvider:
    def __init__(self, day=None):
        self.day = day or now().date()
        self.rows, self.flights, self.log, self.messages = {}, {}, [], []
        self.sync()

    def load_fleet(self):
        data = json.loads(
            Path(__file__).with_name("transfers.json").read_text("utf-8-sig")
        )
        self.cars = {f"GCP-{i:03}": v for i, v in enumerate(data["vehicles"], 1)}
        self.drivers, self.providers = data["drivers"], data["providers"]
        self.routes = data["routes"]
        return data

    def sync(self):
        data = self.load_fleet()
        for n, (name, offset, i) in enumerate(data["reservations"]):
            key = f"T{100 + n}"
            day = self.day + timedelta(days=offset)
            slot = i % 5
            pickup = slot < 3
            start = datetime.combine(day, time(6)) + (150 * (i // 5) + 10 * slot) * MIN
            scheduled = start + (-40 if pickup else 210) * MIN
            airport, carrier, airline, city = data["routes"][i % 3]
            flight = carrier + str(410 + n)
            note = [
                "Meet at arrivals with name board",
                "Family • two child seats",
                "Wheelchair assistance at arrivals",
                "Lobby • oversized ski bags",
                "Group • meet at lobby",
            ][slot]
            native = dict(
                transportation_required=True,
                transfer="Airport",
                carrier=carrier,
                transport_number=flight,
                eta=scheduled.strftime("%H:%M"),
                station=airport,
                source_type="Air",
                opera_notes=note,
            )
            pending = offset >= 0 and i in (10, 11, 20, 25)
            done = offset < 0 or (offset == 0 and i < 5)
            status = (
                "Completed"
                if done
                else (
                    PENDING
                    if pending
                    else (
                        "In Progress"
                        if offset == 0 and i == 5
                        else "Confirmed"
                        if i < 10
                        else "Assigned"
                    )
                )
            )
            self.rows.setdefault(
                key,
                dict(
                    id=key,
                    day=day,
                    full_name=name,
                    confirmation_number=f"NY-{8100 + n}",
                    vip_code="VIP" if slot == 0 else "",
                    movement="Arrival" if pickup else "Departure",
                    stay=dict(
                        arrival_date=day if pickup else day - timedelta(days=3),
                        departure_date=day + timedelta(days=3) if pickup else day,
                    ),
                    kind="Pickup" if pickup else "Drop-off",
                    start=start,
                    original=start,
                    pax=[2, 4, 1, 3, 9][slot],
                    bags=[2, 6, 1, 8, 11][slot],
                    minutes=[80, 80, 65][i % 3],
                    car="" if pending else list(self.cars)[slot],
                    driver="" if pending else self.drivers[slot],
                    status=status,
                    notes=note,
                    usd=[180, 220, 165, 260, 350][slot],
                ),
            )
            self.rows[key]["transport"] = native
            initial = (
                "Landed"
                if done or status == "In Progress"
                else (
                    "Delayed"
                    if i == 16
                    else (
                        "Early" if i == 22 else "Scheduled" if offset > 0 else "On Time"
                    )
                )
            )
            self.flights.setdefault(
                flight,
                dict(
                    airline=airline,
                    origin=city if pickup else airport,
                    destination=airport if pickup else city,
                    scheduled=scheduled,
                    initial=initial,
                    status=initial,
                    changed=False,
                    shift={"Delayed": 35, "Early": -15}.get(initial, 0),
                ),
            )
        self.log.insert(
            0,
            {
                "New York": now().strftime("%b %d %H:%M:%S %Z"),
                "Records retrieved": len(data["reservations"]),
                "Result": "Success • simulated read",
            },
        )

    def flight(self, r):
        return self.flights[r["transport"]["transport_number"]]

    def provider(self, r):
        return self.providers[self.cars[r["car"]][4]] if r["car"] else "Unassigned"

    def select(self, day, **filters):
        return sorted(
            (
                r
                for r in self.rows.values()
                if r["day"] == day
                and all(
                    (
                        self.provider(r)
                        if k == "provider"
                        else r.get(k, r["transport"].get(k))
                    )
                    in values
                    for k, values in filters.items()
                    if values
                )
            ),
            key=lambda r: r["start"],
        )

    def offline(self, car, day):
        return car == "GCP-006" and day < self.day

    def problem(self, r, car, driver, start):
        if start.date() != r["day"] or (start + r["minutes"] * MIN).date() != r["day"]:
            return "Keep the entire trip within the operational day."
        if bool(car) != bool(driver) or driver and driver not in self.drivers:
            return "Select both vehicle and driver."
        if not car:
            return ""
        if car not in self.cars or self.offline(car, r["day"]):
            return "Vehicle out of service."
        if self.cars[car][2] < r["pax"]:
            return "Insufficient passenger capacity."
        if self.cars[car][3] < r["bags"]:
            return "Insufficient luggage capacity."
        for other in self.select(r["day"]):
            if other["id"] == r["id"] or other["status"] == "Cancelled":
                continue
            if start < end(other) and other["start"] < start + r["minutes"] * MIN:
                if other["car"] == car or other["driver"] == driver:
                    return f"Scheduling conflict with {other['id']} until {end(other):%H:%M}. Change vehicle, driver or time."
        return ""

    def update(self, r, car, driver, start, notes):
        error = self.problem(r, car, driver, start)
        if error or r["status"] in (*CLOSED, "In Progress"):
            raise ValueError(error or "Dispatch is locked.")
        r.update(
            car=car,
            driver=driver,
            start=start,
            notes=notes,
            status="Assigned" if car else PENDING,
        )

    def transition(self, r, target):
        status = r["status"]
        if target == "Cancelled" and status in (PENDING, "Assigned", "Confirmed"):
            r["status"] = target
            return
        if target != FLOW.get(status) or not target:
            raise ValueError("Invalid service transition.")
        if target != "Completed" and self.flight(r)["status"] == "Cancelled":
            raise ValueError("Flight cancelled. Review the flight before dispatch.")
        if target == "In Progress" and any(
            o["status"] == target
            and (o["driver"] == r["driver"] or o["car"] == r["car"])
            for o in self.select(r["day"])
        ):
            raise ValueError("Finish the active trip for this vehicle or driver first.")
        r["status"] = target

    def fleet(self, day):
        for car, (name, kind, pax, bags, p) in self.cars.items():
            trips = [
                r for r in self.select(day, car=[car]) if r["status"] not in CLOSED
            ]
            active = next((r for r in trips if r["status"] == "In Progress"), None)
            upcoming = next((r for r in trips if r is not active), None)
            yield dict(
                ID=car,
                Vehicle=name,
                Type=kind,
                Seats=pax,
                Bags=bags,
                Provider=self.providers[p],
                Status=(
                    "Out of Service"
                    if self.offline(car, day)
                    else "On Trip"
                    if active
                    else "Reserved"
                    if trips
                    else "Available"
                ),
                Driver=(active or upcoming or {}).get("driver", "—"),
                Next=(
                    f"{upcoming['start']:%H:%M} • {upcoming['id']}" if upcoming else "—"
                ),
            )

    def metrics(self, day):
        rows = [r for r in self.select(day) if r["status"] != "Cancelled"]
        statuses = [r["status"] for r in rows]
        pickups = sum(r["kind"] == "Pickup" for r in rows)
        return {
            "Airport Pickups": pickups,
            "Airport Drop-offs": len(rows) - pickups,
            "Total Transportation Services": len(rows),
            "Total Guests": sum(r["pax"] for r in rows),
            "Available Vehicles": sum(
                v["Status"] == "Available" for v in self.fleet(day)
            ),
            PENDING: statuses.count(PENDING),
            "Assigned Services": statuses.count("Assigned")
            + statuses.count("Confirmed"),
            "In Progress": statuses.count("In Progress"),
            "Completed Services": statuses.count("Completed"),
            "Delayed Flights": len(
                {
                    r["transport"]["transport_number"]
                    for r in rows
                    if self.flight(r)["status"] == "Delayed"
                }
            ),
        }


def end(r):
    return r["start"] + r["minutes"] * MIN


def simulate(f, status):
    restore = status == "Restore"
    status = f["initial"] if restore else status
    shift = {
        "Delayed": 35 if restore else 70,
        "Early": -15 if restore else -25,
        "Landed": 0 if restore else f["shift"],
    }.get(status, 0)
    f.update(status=status, shift=shift, changed=True)


def proposal(m, r):
    return r["original"] + MIN * m.flight(r)["shift"]


def message(m, r, channel):
    t = r["transport"]
    car = m.cars[r["car"]][0] if r["car"] else "Unassigned"
    route = (
        f"{r['type']} • {r['location']} → {r['destination']}\n"
        if "location" in r
        else ""
    )
    details = (
        f"GCP Hotel • {r['confirmation_number']} • {r['kind']} • {r['status']}\n"
        f"{t['station']} • {t['transport_number']} ({m.flight(r)['status']})\n"
        f"{route}Pickup {r['start']:%b %d, %Y %H:%M} New York\n{car} • {r['driver'] or 'Unassigned'}\n{r['notes']}"
    )
    if channel == "SMS":
        return r["full_name"] + " • " + details.replace("\n", " · ")
    return f"Dear {r['full_name']},\n\nHere are your airport transfer details.\n\n{details}\n\nGCP Hotel Concierge"


def send(m, r, channel, driver):
    for recipient in [r["full_name"]] + (
        [r["driver"]] if driver and r["driver"] else []
    ):
        body = message(m, r, channel)
        if recipient == r["driver"]:
            body = message(m, r, "SMS")
        m.messages.insert(
            0,
            dict(
                Time=now().isoformat(timespec="seconds"),
                ID=r["id"],
                Recipient=recipient,
                Channel="SMS" if recipient == r["driver"] else channel,
                Result="Simulated",
                Message=body,
            ),
        )
