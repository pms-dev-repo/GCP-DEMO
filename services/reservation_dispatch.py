"""Session-owned dispatch for the commercial reservation providers."""

from datetime import datetime, time, timedelta
from itertools import zip_longest

from services.dispatch import MIN, MockProvider, now
from services.guest_service import load_guests
from services.guest_sms_service import load_sms_departures

DIRECTIONS = {"Pickup": "arrival_date", "Drop-off": "departure_date"}


class ReservationDispatch(MockProvider):
    def __init__(self, code):
        self.code = code
        self.day = now().date()
        self.rows, self.flights, self.messages, self.log = {}, {}, [], []
        self.declined = set()
        self.load_fleet()
        self.sync()

    @classmethod
    def commercial(cls, code):
        model = cls(code)
        for offset in range(-7, 8):
            model._seed_day(model.day + timedelta(days=offset))
        model.log.clear()
        model.sync("Opening manifest")
        return model

    def _seed_day(self, day):
        # Reserve the first guest of each list for the interactive walkthrough.
        lists = [self.guests(day, kind) for kind in DIRECTIONS]
        count = round(sum(map(len, lists)) * 0.60)
        selected = [
            g
            for pair in zip_longest(*(rows[1:] for rows in lists))
            for g in pair
            if g is not None
        ][:count]
        cars = list(self.cars)
        for i, guest in enumerate(selected):
            pickup = guest["stay"]["arrival_date"] == day
            kind = "Pickup" if pickup else "Drop-off"
            airport, carrier, airline, city = self.routes[i % len(self.routes)]
            start = datetime.combine(day, time(6)) + MIN * (
                i * 790 // max(1, count - 1)
            )
            flight = start + MIN * (-45 if pickup else 210)
            hotel, terminal = "GCP Hotel", airport + " Airport"
            stay = guest["stay"]
            pax = stay["adults"] + stay["children"]
            draft = self.draft(
                guest,
                kind,
                flight.time(),
                airport,
                airline,
                f"{carrier}{310 + i * 23}",
                id="",
                start=start,
                pax=pax,
                bags=pax,
                minutes=65 if airport == "LGA" else 85,
                location=terminal if pickup else hotel,
                destination=hotel if pickup else terminal,
                type="Private Transfer",
                provider="",
                usd=150 + 15 * pax,
                notes=(
                    "Meet at arrivals with name board."
                    if pickup
                    else "Meet in the hotel lobby."
                )
                + (" Child seat requested." if stay["children"] else ""),
            )
            draft["schedule"]["origin" if pickup else "destination"] = city
            driver = self.drivers[i % len(self.drivers)]
            rotation = i % len(cars)
            car = next(
                (
                    v
                    for v in cars[rotation:] + cars[:rotation]
                    if not self.problem(draft, v, driver, start)
                ),
                "",
            )
            if day >= self.day and i == count - 2:
                car = ""
            if day >= self.day and i == count - 1 and car:
                driver = ""
            row = self.save(dict(draft, car=car, driver=driver))
            if not car or not driver:
                continue
            if day < self.day or (day == self.day and i < 3):
                row["status"] = "Completed"
                self.flight(row).update(status="Landed", initial="Landed")
            elif day == self.day and i == 3:
                row["status"] = "In Progress"
            elif i % 3:
                row["status"] = "Confirmed"
            if day == self.day and i == 6:
                self.flight(row).update(status="Delayed", initial="Delayed", shift=35)

    def sync(self, action="Refresh", row=None):
        self.log.insert(
            0,
            {
                "New York": now().strftime("%b %d %H:%M:%S %Z"),
                "Action": action,
                "Service": row["id"] if row else "",
                "Result": "Success · simulated",
            },
        )

    def guests(self, day, kind, search="", vip="All", status="All"):
        source = (
            load_guests(self.code, arrival_from=day, arrival_to=day)
            if kind == "Pickup"
            else load_sms_departures(self.code, day)
        )
        return [
            g
            for g in source
            if (vip == "All" or bool(g["vip_code"]) == (vip == "VIP"))
            and (status == "All" or self.status(g, kind) == status)
            and search.strip().casefold()
            in " ".join(
                g[k] for k in ("full_name", "confirmation_number", "room")
            ).casefold()
        ]

    def latest(self, guest, kind):
        return next(
            (
                r
                for r in reversed(self.rows.values())
                if (r["reservation_id"], r["kind"]) == (guest["id"], kind)
            ),
            None,
        )

    def status(self, guest, kind):
        if (guest["id"], kind) in self.declined:
            return "Not Required"
        r = self.latest(guest, kind)
        return r["status"] if r else "Not Assigned"

    def decline(self, guest, kind):
        r = self.latest(guest, kind)
        if r and r["status"] != "Cancelled":
            raise ValueError("Cancel the existing service first.")
        self.declined.add((guest["id"], kind))
        self.sync(f"{guest['confirmation_number']} · {kind} not required")

    def provider(self, r):
        return r.get("provider") or super().provider(r)

    def flight(self, r):
        return self.flights.get(r["flight_key"]) or r["schedule"]

    def draft(self, guest, kind, scheduled, airport, airline, number, **fields):
        day = guest["stay"][DIRECTIONS[kind]]
        pickup = kind == "Pickup"
        number = number.strip().upper()
        flight_key = (day, kind, airport, number)
        schedule = dict(
            airline=airline.strip(),
            scheduled=datetime.combine(day, scheduled),
            origin="Inbound" if pickup else airport,
            destination=airport if pickup else "Outbound",
            initial="Scheduled",
            status="Scheduled",
            changed=False,
            shift=0,
        )
        transport = dict(
            transportation_required=True,
            transfer="Airport",
            carrier=airline.strip(),
            transport_number=number,
            eta=scheduled.strftime("%H:%M"),
            station=airport,
            source_type="Air",
            opera_notes=fields["notes"],
        )
        return dict(
            reservation_id=guest["id"],
            full_name=guest["full_name"],
            confirmation_number=guest["confirmation_number"],
            vip_code=guest["vip_code"],
            stay=guest["stay"],
            movement="Arrival" if pickup else "Departure",
            kind=kind,
            day=day,
            transport=transport,
            flight_key=flight_key,
            schedule=schedule,
            status="Assigned",
            **fields,
        )

    def save(self, draft, existing=None):
        r = dict(draft)
        kind = r["kind"]
        guest = next(
            (g for g in self.guests(r["day"], kind) if g["id"] == r["reservation_id"]),
            None,
        )
        if not guest:
            raise ValueError("Reservation unavailable.")
        last = self.latest(guest, kind)
        if existing is not None:
            if existing is not last or existing["status"] not in (
                "Assigned",
                "Confirmed",
            ):
                raise ValueError("This service is locked.")
        elif last and last["status"] != "Cancelled":
            raise ValueError("Service already exists.")
        r["id"] = existing["id"] if existing else f"T{100 + len(self.rows)}"
        t = r["transport"]
        if not all(
            (
                t["transport_number"],
                t["carrier"],
                r["location"].strip(),
                r["destination"].strip(),
            )
        ):
            raise ValueError(
                "Enter airline, flight number, pickup location and destination."
            )
        error = self.problem(r, r["car"], r["driver"], r["start"])
        if error:
            raise ValueError(error)
        key = r["flight_key"]
        old = self.flights.get(key)
        if old and any(old[k] != r["schedule"][k] for k in ("scheduled", "airline")):
            if any(
                o["id"] != r["id"] and o["flight_key"] == key
                for o in self.rows.values()
            ):
                raise ValueError(
                    "Use the existing flight time and airline for this shared flight."
                )
            old = None
        schedule = r.pop("schedule")
        self.flights[key] = old or schedule
        r["original"] = r["start"] - self.flight(r)["shift"] * MIN
        self.rows[r["id"]] = r
        self.declined.discard((guest["id"], kind))
        self.sync("Edit" if existing else "Create", r)
        return r

    def update(self, r, car, driver, start, notes):
        super().update(r, car, driver, start, notes)
        r["status"] = "Assigned"
        r["transport"]["opera_notes"] = notes
        r["original"] = start - self.flight(r)["shift"] * MIN
        self.sync("Edit", r)

    def transition(self, r, target):
        if target == "Confirmed" and not (r["car"] and r["driver"]):
            raise ValueError("Assign a vehicle and driver before confirmation.")
        super().transition(r, target)
        if target == "Cancelled":
            r["transport"]["transportation_required"] = False
            self.sync("Cancel", r)

    def dashboard(self, day):
        metrics = self.metrics(day)
        result = {}
        for kind, name in zip(DIRECTIONS, ["Arrivals", "Departures"]):
            states = [self.status(g, kind) for g in self.guests(day, kind)]
            result[("Today's " if day == now().date() else "") + name] = len(states)
            result[kind + "s Assigned"] = sum(
                s not in ("Not Assigned", "Not Required", "Cancelled") for s in states
            )
            result[kind + "s Not Assigned"] = states.count("Not Assigned")
            result[kind + "s Not Required"] = states.count("Not Required")
        result.update(
            {
                "Total Transfers": metrics["Total Transportation Services"],
                "Confirmed Transfers": len(self.select(day, status=["Confirmed"])),
                "In Progress": metrics["In Progress"],
                "Completed Transfers": metrics["Completed Services"],
                "Delayed Flights": metrics["Delayed Flights"],
                "Available Vehicles": metrics["Available Vehicles"],
                "Total Guests": metrics["Total Guests"],
                "Cancelled": len(self.select(day, status=["Cancelled"])),
            }
        )
        return result
