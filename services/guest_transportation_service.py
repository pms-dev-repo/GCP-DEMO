from __future__ import annotations

import hashlib
from datetime import date
from typing import Any

import streamlit as st

from core.config import load_client_config
from services.database import get_reports_supabase, get_supabase
from services.guest_service import map_ohip_reservation
from services.ohip_client import OhipClient
from services.ohip_config import load_ohip_config


ARRIVALS_VIEW = "vw_daily_arrivals_transportation"
DEPARTURES_VIEW = "vw_daily_departures_transportation"
ASSIGNMENTS_TABLE = "guest_transportation_assignments"


def _text(value: Any) -> str:
    return str(value or "").strip()


def _is_true(value: Any) -> bool:
    if value is True:
        return True
    if isinstance(value, (int, float)):
        return value == 1
    return _text(value).casefold() in {"true", "t", "yes", "y", "1"}


def _record_key(direction: str, row: dict[str, Any]) -> str:
    movement_date = row.get("arrival_date" if direction == "Arrival" else "departure_date")
    identity = row.get("confirmation_no") or row.get("guest_name")
    raw = "|".join(
        (
            _text(row.get("client_code")),
            direction,
            _text(movement_date),
            _text(identity).casefold(),
            _text(row.get("room_no")),
        )
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def _airport_label(row: dict[str, Any], prefix: str) -> str:
    name = _text(row.get(f"{prefix}_airport"))
    code = _text(row.get(f"{prefix}_iata"))
    if name and code:
        return f"{name} ({code})"
    return name or code


def _map_arrival(row: dict[str, Any]) -> dict[str, Any]:
    has_transfer = bool(_text(row.get("transport_direction")))
    record_key = _record_key("Arrival", row)
    return {
        "id": record_key,
        "full_name": _text(row.get("guest_name")) or "Unknown guest",
        "confirmation_number": row.get("confirmation_no") or "",
        "room": row.get("room_no") or "",
        "room_type": _text(row.get("room_type")),
        "movement": "Arrivals",
        "reservation_status": _text(row.get("reservation_status")),
        "stay": {
            "arrival_date": row.get("arrival_date"),
            "departure_date": row.get("departure_date"),
            "adults": row.get("adults") or 0,
            "children": row.get("children") or 0,
        },
        "transport": {
            "transfer": "Airport pickup" if has_transfer else "None",
            "eta": _text(row.get("transport_time") or row.get("arrival_time")),
            "flight": _text(row.get("transport_flight") or row.get("arrival_carrier_code")),
            "pickup_location": _airport_label(row, "destination"),
            "destination": "",
            "source_type": _text(row.get("transport_type")),
        },
    }


def _map_departure(row: dict[str, Any]) -> dict[str, Any]:
    record_key = _record_key("Departure", row)
    return {
        "id": record_key,
        "full_name": _text(row.get("guest_name")) or "Unknown guest",
        "confirmation_number": "",
        "room": row.get("room_no") or "",
        "room_type": _text(row.get("room_type")),
        "movement": "Departures",
        "reservation_status": _text(row.get("reservation_status")),
        "stay": {
            "arrival_date": row.get("arrival_date"),
            "departure_date": row.get("departure_date"),
            "adults": row.get("adults") or 0,
            "children": row.get("children") or 0,
        },
        "transport": {
            "transfer": "Airport drop-off",
            "eta": _text(row.get("transport_time") or row.get("departure_time")),
            "flight": _text(row.get("transport_flight")),
            "pickup_location": "",
            "destination": _airport_label(row, "destination"),
            "source_type": _text(row.get("transport_type")),
        },
    }


def _load_legacy_transportation_guests(client_code: str) -> list[dict[str, Any]]:
    """Load the operational views and assignments for the active property.

    The transportation views are already scoped to the available property data
    and do not expose a ``client_code`` column, so they must not be filtered by
    client at the REST layer. Saved dispatch assignments remain isolated by the
    active GCP client code.
    """
    client = get_reports_supabase()
    arrivals = (
        client.table(ARRIVALS_VIEW)
        .select("*")
        .execute()
    )
    departures = (
        client.table(DEPARTURES_VIEW)
        .select("*")
        .execute()
    )

    guests = [_map_arrival(dict(row)) for row in (arrivals.data or [])]
    guests.extend(_map_departure(dict(row)) for row in (departures.data or []))

    assignments = (
        get_supabase()
        .table(ASSIGNMENTS_TABLE)
        .select("*")
        .eq("client_code", client_code)
        .execute()
    )
    assignments_by_key = {
        _text(row.get("record_key")): dict(row)
        for row in (assignments.data or [])
    }
    for guest in guests:
        assignment = assignments_by_key.get(_text(guest.get("id")))
        if assignment:
            guest["transport_assignment"] = assignment

    return guests


def _first_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return next((dict(item) for item in value if isinstance(item, dict)), {})
    return {}


def _primary_reservation_guest(record: dict[str, Any]) -> dict[str, Any]:
    guests = record.get("reservationGuests") or []
    if isinstance(guests, dict):
        guests = guests.get("reservationGuest") or guests.get("guest") or []
    if not isinstance(guests, list):
        return _first_mapping(record.get("reservationGuest"))
    primary = next(
        (
            dict(item)
            for item in guests
            if isinstance(item, dict) and item.get("primary") is True
        ),
        None,
    )
    return primary or _first_mapping(guests)


def _reservation_transport(
    record: dict[str, Any],
    primary_guest: dict[str, Any],
    transport_key: str,
) -> dict[str, Any]:
    """Return the most complete transport entry from all reservation guests."""
    guests = record.get("reservationGuests") or []
    if isinstance(guests, dict):
        guests = guests.get("reservationGuest") or guests.get("guest") or []
    candidates = [primary_guest]
    if isinstance(guests, list):
        candidates.extend(
            dict(item)
            for item in guests
            if isinstance(item, dict) and item is not primary_guest
        )

    def transport_number(transport: dict[str, Any]) -> str:
        return _text(
            transport.get("transportCode")
            or transport.get("transportNumber")
            or transport.get("transportNo")
            or transport.get("transportationCode")
            or transport.get("transportationNumber")
        )

    best: dict[str, Any] = {}
    best_score = -1
    for guest in candidates:
        transport = _first_mapping(guest.get(transport_key))
        if not transport:
            continue
        score = (
            (8 if transport_number(transport) else 0)
            + (4 if _text(transport.get("carrierCode")) else 0)
            + (2 if _text(transport.get("dateTime")) else 0)
            + (1 if _is_true(transport.get("transportationReqd")) else 0)
        )
        if score > best_score:
            best = transport
            best_score = score
    return best


def _reservation_id(record: dict[str, Any]) -> str:
    identifiers = record.get("reservationIdList") or []
    if isinstance(identifiers, dict):
        identifiers = identifiers.get("reservationId") or identifiers.get("ids") or []
    if not isinstance(identifiers, list):
        return ""
    for item in identifiers:
        if (
            isinstance(item, dict)
            and str(item.get("type") or "").casefold() == "reservation"
        ):
            return _text(item.get("id"))
    return ""


def _typed_reservation_identifier(record: dict[str, Any], identifier_type: str) -> str:
    identifiers = record.get("reservationIdList") or []
    if isinstance(identifiers, dict):
        identifiers = identifiers.get("reservationId") or identifiers.get("ids") or []
    if not isinstance(identifiers, list):
        return ""
    return next(
        (
            _text(item.get("id"))
            for item in identifiers
            if isinstance(item, dict)
            and str(item.get("type") or "").casefold() == identifier_type.casefold()
            and _text(item.get("id"))
        ),
        "",
    )


def _linked_reservations(record: dict[str, Any]) -> list[dict[str, Any]]:
    linked = _first_mapping(record.get("linkedReservation"))
    reservations = linked.get("reservationInfo") or []
    if isinstance(reservations, dict):
        reservations = [reservations]
    if not isinstance(reservations, list):
        return []

    result: list[dict[str, Any]] = []
    for item in reservations:
        if not isinstance(item, dict):
            continue
        time_span = _first_mapping(item.get("timeSpan"))
        reservation_id = _typed_reservation_identifier(item, "Reservation")
        confirmation = _typed_reservation_identifier(item, "Confirmation")
        room = _text(item.get("room"))
        room_type = _text(item.get("roomType"))
        if room_type.upper() == "PM" or room.startswith("9"):
            continue
        result.append(
            {
                "reservation_id": reservation_id,
                "confirmation_number": confirmation,
                "guest_name": " ".join(
                    value
                    for value in (
                        _text(item.get("givenName")),
                        _text(item.get("surname")),
                    )
                    if value
                ),
                "room": room,
                "room_type": room_type,
                "arrival_date": _text(time_span.get("startDate")),
                "departure_date": _text(time_span.get("endDate")),
                "adults": int(item.get("adultCount") or 0),
                "children": int(item.get("childCount") or 0),
                "status": _text(item.get("reservationStatus")),
                "link_type": _text(item.get("linkReservationType")),
            }
        )
    return result


def _assign_travel_groups(guests: list[dict[str, Any]]) -> None:
    """Resolve partial and transitive OPERA links into consistent groups."""
    parent: dict[str, str] = {}

    def find(value: str) -> str:
        parent.setdefault(value, value)
        if parent[value] != value:
            parent[value] = find(parent[value])
        return parent[value]

    def union(left: str, right: str) -> None:
        left_root = find(left)
        right_root = find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    guest_keys: list[tuple[dict[str, Any], str]] = []
    for guest in guests:
        own_key = _text(guest.get("reservation_id")) or _text(
            guest.get("confirmation_number")
        )
        if not own_key:
            continue
        guest_keys.append((guest, own_key))
        find(own_key)
        for linked in guest.get("linked_reservations") or []:
            if not isinstance(linked, dict):
                continue
            linked_key = _text(linked.get("reservation_id")) or _text(
                linked.get("confirmation_number")
            )
            if linked_key:
                union(own_key, linked_key)

    components: dict[str, set[str]] = {}
    for key in parent:
        components.setdefault(find(key), set()).add(key)

    for guest, own_key in guest_keys:
        members = components.get(find(own_key), {own_key})
        if len(members) <= 1:
            guest["travel_group_id"] = ""
            guest["travel_group_size"] = 1
            continue
        group_source = "|".join(sorted(members))
        guest["travel_group_id"] = (
            f"TG-{hashlib.sha256(group_source.encode('utf-8')).hexdigest()[:6].upper()}"
        )
        guest["travel_group_size"] = len(members)


def _transport_time(value: Any) -> str:
    text = _text(value)
    if not text:
        return ""
    time_part = text.rsplit("T", 1)[-1].rsplit(" ", 1)[-1]
    pieces = time_part.split(":")
    # OHIP can return a date-only expected-time value. It is not a usable
    # transportation time and must not be displayed as one.
    return ":".join(pieces[:2]) if len(pieces) >= 2 else ""


def _transfer_type(direction: str, transport: dict[str, Any]) -> str:
    if not _is_true(transport.get("transportationReqd")):
        return "None"
    source_type = _text(transport.get("type")).casefold()
    if "taxi" in source_type:
        return "Taxi"
    if "shuttle" in source_type:
        return "Shuttle"
    if "private" in source_type or "car" in source_type:
        return "Private car"
    return "Airport pickup" if direction == "Arrival" else "Airport drop-off"


def map_ohip_transportation_reservation(
    record: dict[str, Any],
    direction: str,
) -> dict[str, Any]:
    """Map one full RSV getReservation record to the transportation contract."""
    movement = "Arrivals" if direction == "Arrival" else "Departures"
    primary_guest = _primary_reservation_guest(record)
    normalized = {**record, "reservationGuest": primary_guest}
    guest = map_ohip_reservation(normalized, movement)
    guest["reservation_id"] = _reservation_id(record)

    room_stay = _first_mapping(record.get("roomStay"))
    current_room = _first_mapping(room_stay.get("currentRoomInfo"))
    if current_room:
        guest["room"] = _text(current_room.get("roomId")) or guest.get("room", "")
        guest["room_type"] = _text(current_room.get("roomType")) or guest.get(
            "room_type", ""
        )

    transport_key = "arrivalTransport" if direction == "Arrival" else "departureTransport"
    transport = _reservation_transport(record, primary_guest, transport_key)
    expected_times = _first_mapping(room_stay.get("expectedTimes"))
    expected_key = (
        "reservationExpectedArrivalTime"
        if direction == "Arrival"
        else "reservationExpectedDepartureTime"
    )
    station = _text(transport.get("stationCode"))
    carrier = _text(transport.get("carrierCode")).upper()
    # Depending on the OPERA/OHIP payload version, the field labelled
    # "Transport Number" can be returned under different JSON keys. Preserve
    # values such as TBA as well as ordinary vehicle/transfer codes.
    transport_number = _text(
        transport.get("transportCode")
        or transport.get("transportNumber")
        or transport.get("transportNo")
        or transport.get("transportationCode")
        or transport.get("transportationNumber")
    ).upper()
    transportation_required = _is_true(transport.get("transportationReqd"))
    guest["transport"] = {
        "transfer": _transfer_type(direction, transport),
        "eta": _transport_time(
            transport.get("dateTime") or expected_times.get(expected_key)
        ),
        # Keep Carrier and Transport Number separate, matching OPERA's fields.
        # ``flight`` remains a compatibility alias used by existing search UI.
        "flight": carrier,
        "carrier": carrier,
        "transport_number": transport_number,
        "station": station,
        "pickup_location": station if direction == "Arrival" else "",
        "destination": station if direction == "Departure" else "",
        "source_type": _text(transport.get("type")),
        "comments": _text(transport.get("comments")),
        "opera_notes": _text(transport.get("comments")),
        "transportation_required": transportation_required,
    }
    linked_reservations = _linked_reservations(record)
    guest["linked_reservations"] = linked_reservations
    if linked_reservations:
        group_members = {
            value
            for value in (
                _reservation_id(record),
                _text(guest.get("confirmation_number")),
                *(
                    item.get("reservation_id") or item.get("confirmation_number")
                    for item in linked_reservations
                ),
            )
            if value
        }
        group_source = "|".join(sorted(group_members))
        guest["travel_group_id"] = (
            f"TG-{hashlib.sha256(group_source.encode('utf-8')).hexdigest()[:6].upper()}"
        )
        guest["travel_group_size"] = len(linked_reservations) + 1
    else:
        guest["travel_group_id"] = ""
        guest["travel_group_size"] = 1
    return guest


class OhipTransportationSource:
    """Read-only, injectable OHIP source for daily transportation records."""

    def __init__(self, client: OhipClient) -> None:
        self.client = client

    def _search_all(self, search_type: str, business_date: date) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        page_size = 200
        while len(records) < 5000:
            result = self.client.search_reservations(
                search_type=search_type,
                start_date=business_date,
                end_date=business_date,
                limit=page_size,
                offset=len(records),
            )
            records.extend(result.records)
            if len(result.records) < page_size:
                break
        return records

    def load(self, business_date: date) -> list[dict[str, Any]]:
        summaries = [
            ("Arrival", record)
            for record in self._search_all("Arrival", business_date)
        ]
        summaries.extend(
            ("Departure", record)
            for record in self._search_all("Departure", business_date)
        )
        details: dict[str, dict[str, Any]] = {}
        guests: list[dict[str, Any]] = []
        for direction, summary in summaries:
            reservation_id = _reservation_id(summary)
            if not reservation_id:
                continue
            if reservation_id not in details:
                result = self.client.get_reservation(reservation_id)
                details[reservation_id] = result.records[0] if result.records else summary
            guests.append(
                map_ohip_transportation_reservation(details[reservation_id], direction)
            )
        _assign_travel_groups(guests)
        return guests


@st.cache_resource(show_spinner=False)
def _get_transport_ohip_client(client_code: str) -> OhipClient:
    config = load_client_config(client_code)
    return OhipClient(load_ohip_config(config))


@st.cache_data(show_spinner=False, ttl=300)
def _load_ohip_transportation_guests(
    client_code: str,
    business_date: date,
) -> list[dict[str, Any]]:
    source = OhipTransportationSource(_get_transport_ohip_client(client_code))
    return source.load(business_date)


def _merge_assignments(
    client_code: str,
    guests: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    assignments = (
        get_supabase()
        .table(ASSIGNMENTS_TABLE)
        .select("*")
        .eq("client_code", client_code)
        .execute()
    )
    assignments_by_key = {
        _text(row.get("record_key")): dict(row)
        for row in (assignments.data or [])
    }
    for guest in guests:
        assignment = assignments_by_key.get(_text(guest.get("id")))
        if assignment:
            guest["transport_assignment"] = assignment
    return guests


def _is_pm_room(guest: dict[str, Any]) -> bool:
    room_type = _text(guest.get("room_type")).upper()
    room = _text(guest.get("room"))
    return room_type == "PM" or room.startswith("9")


def load_transportation_guests(
    client_code: str,
    business_date: date | None = None,
) -> list[dict[str, Any]]:
    """Load OHIP reservations and merge live operational assignments."""
    config = load_client_config(client_code)
    provider = str(config.get("client", {}).get("data_provider") or "demo").lower()
    if provider != "ohip":
        return [
            guest
            for guest in _load_legacy_transportation_guests(client_code)
            if not _is_pm_room(guest)
        ]
    guests = _load_ohip_transportation_guests(
        client_code,
        business_date or date.today(),
    )
    operational_guests = [guest for guest in guests if not _is_pm_room(guest)]
    return _merge_assignments(client_code, operational_guests)


def save_transportation_assignment(
    client_code: str,
    guest: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    direction = "Arrival" if guest.get("movement") == "Arrivals" else "Departure"
    stay = guest.get("stay", {}) or {}
    movement_date = stay.get("arrival_date" if direction == "Arrival" else "departure_date")
    record = {
        "record_key": _text(guest.get("id")),
        "client_code": client_code,
        "direction": direction,
        "movement_date": movement_date,
        "guest_name": _text(guest.get("full_name")),
        # OPERA owns every transportation field. GCP persists only its internal
        # operational note and never writes reservation transport data to OHIP.
        "notes": _text(payload.get("notes")),
    }
    response = (
        get_supabase()
        .table(ASSIGNMENTS_TABLE)
        .upsert(record, on_conflict="record_key")
        .execute()
    )
    return dict(response.data[0]) if response.data else record
