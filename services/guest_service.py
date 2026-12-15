from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

import streamlit as st

from core.config import BASE_DIR, load_client_config
from services.ohip_client import OhipClient
from services.ohip_config import load_ohip_config

DATE_FORMATS = ("%b %d, %Y", "%Y-%m-%d", "%d %B %Y")


def _guest_data_path(client_code: str) -> Path:
    config = load_client_config(client_code)
    client = config.get("client", {})
    data_folder = str(client.get("data_folder") or client_code)
    return BASE_DIR / "data" / data_folder / "guests.json"


def _load_demo_guests(client_code: str) -> list[dict[str, Any]]:
    path = _guest_data_path(client_code)

    if not path.is_file():
        raise FileNotFoundError(
            f"Guest data file not found for '{client_code}': {path}"
        )

    with path.open("r", encoding="utf-8") as file:
        payload = json.load(file)

    guests = payload.get("guests", [])
    if not isinstance(guests, list):
        raise ValueError(f"Invalid guests.json format: {path}")
    return guests


def _first_mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return next((item for item in value if isinstance(item, dict)), {})
    return {}


def _first_text(*values: Any) -> str:
    for value in values:
        if isinstance(value, (str, int, float)) and str(value).strip():
            return str(value).strip()
    return ""


def _first_mapping_text(items: Any, key: str) -> str:
    if isinstance(items, dict):
        items = [items]
    if not isinstance(items, list):
        return ""
    return _first_text(
        *(item.get(key) for item in items if isinstance(item, dict))
    )


def _reservation_identifier(record: dict[str, Any]) -> str:
    identifiers = record.get("reservationIdList") or record.get("reservationIds") or []
    for identifier in identifiers if isinstance(identifiers, list) else []:
        if not isinstance(identifier, dict):
            continue
        if str(identifier.get("type") or "").lower() == "reservation":
            value = _first_text(identifier.get("id"), identifier.get("value"))
            if value:
                return value
    first = _first_mapping(identifiers)
    return _first_text(
        first.get("id"),
        record.get("reservationId"),
        record.get("id"),
    )


def _confirmation_number(record: dict[str, Any]) -> str:
    identifiers = record.get("reservationIdList") or []
    for identifier in identifiers if isinstance(identifiers, list) else []:
        if not isinstance(identifier, dict):
            continue
        identifier_type = str(identifier.get("type") or "").lower()
        if "confirmation" in identifier_type:
            return _first_text(identifier.get("id"), identifier.get("value"))
    return _first_text(record.get("confirmationNumber"), record.get("confirmationNo"))


def _profile_details(record: dict[str, Any]) -> tuple[str, str, str, str, str, str]:
    guest = _first_mapping(record.get("reservationGuest"))
    profile_info = _first_mapping(guest.get("profileInfo"))
    profile = _first_mapping(profile_info.get("profile") or guest.get("profile"))
    customer = _first_mapping(profile.get("customer") or profile.get("individual"))
    person_name = _first_mapping(
        customer.get("personName")
        or customer.get("personNames")
        or profile.get("personName")
    )
    first_name = _first_text(
        guest.get("givenName"),
        person_name.get("givenName"),
        person_name.get("firstName"),
        guest.get("firstName"),
    )
    last_name = _first_text(
        guest.get("surname"),
        person_name.get("surname"),
        person_name.get("lastName"),
        guest.get("lastName"),
    )
    full_name = _first_text(
        guest.get("guestName"),
        person_name.get("displayName"),
        " ".join(value for value in (first_name, last_name) if value),
    )

    emails = profile.get("emails") or customer.get("emails") or []
    email_info = _first_mapping(_first_mapping(emails).get("emailInfo") or emails)
    email = _first_mapping(email_info.get("email") or email_info)
    email_address = _first_text(
        guest.get("email"),
        email.get("address"),
        email.get("emailAddress"),
        email_info.get("emailAddress"),
    )

    phones = profile.get("telephones") or customer.get("telephones") or []
    phone_info = _first_mapping(_first_mapping(phones).get("telephoneInfo") or phones)
    phone = _first_mapping(phone_info.get("telephone") or phone_info)
    phone_number = _first_text(
        guest.get("phoneNumber"),
        phone.get("phoneNumber"),
        phone.get("number"),
        phone_info.get("phoneNumber"),
    )
    title = _first_text(
        *(source.get(field) for source in (person_name, customer, guest, profile)
          for field in ("nameTitle", "title", "salutation"))
    )
    return first_name, last_name, full_name or "Unknown guest", email_address, phone_number, title


def map_ohip_reservation(record: dict[str, Any], movement: str) -> dict[str, Any]:
    room_stay = _first_mapping(record.get("roomStay"))
    room_rates = room_stay.get("roomRates") or []
    current_room = _first_mapping(room_stay.get("currentRoomInfo"))
    guest_counts = _first_mapping(room_stay.get("guestCounts"))
    expected_times = _first_mapping(room_stay.get("expectedTimes"))
    reservation_guest = _first_mapping(record.get("reservationGuest"))
    profile_info = _first_mapping(reservation_guest.get("profileInfo"))
    profile = _first_mapping(
        profile_info.get("profile") or reservation_guest.get("profile")
    )
    customer = _first_mapping(profile.get("customer") or profile.get("individual"))
    vip = _first_mapping(reservation_guest.get("vip"))
    source_of_sale = _first_mapping(record.get("sourceOfSale"))
    first_name, last_name, full_name, email, phone, title = _profile_details(record)
    reservation_id = _reservation_identifier(record)
    confirmation_number = _confirmation_number(record)
    arrival_date = _first_text(
        room_stay.get("arrivalDate"), record.get("arrivalDate")
    )
    departure_date = _first_text(
        room_stay.get("departureDate"), record.get("departureDate")
    )
    prefix = "arr" if movement == "Arrivals" else "dep"
    stable_id = reservation_id or confirmation_number or f"unknown-{full_name}"
    return {
        "id": f"{prefix}-{stable_id}",
        "reservation_id": reservation_id,
        "movement": movement,
        "confirmation_number": confirmation_number,
        "reservation_status": _first_text(
            record.get("reservationStatus"), room_stay.get("reservationStatus")
        ),
        "first_name": first_name,
        "last_name": last_name,
        "full_name": full_name,
        "profile_title": title,
        "email": email,
        "phone": phone,
        "vip_level": _first_text(
            customer.get("vipStatus"),
            customer.get("vipCode"),
            vip.get("vipCode"),
        ),
        "vip_code": _first_text(
            customer.get("vipStatus"),
            customer.get("vipCode"),
            vip.get("vipCode"),
        ),
        "market_code": _first_mapping_text(room_rates, "marketCode"),
        "source_code": _first_text(
            _first_mapping_text(room_rates, "sourceCode"),
            source_of_sale.get("sourceCode"),
        ),
        "room": _first_text(
            current_room.get("roomId"),
            current_room.get("roomNumber"),
            current_room.get("roomNo"),
            room_stay.get("roomId"),
            room_stay.get("roomNumber"),
            record.get("room"),
        ),
        "room_type": _first_text(
            current_room.get("roomType"),
            room_stay.get("roomType"),
            _first_mapping_text(room_rates, "roomType"),
        ),
        "stay": {
            "arrival_date": arrival_date,
            "departure_date": departure_date,
            "adults": guest_counts.get("adults") or room_stay.get("adultCount") or room_stay.get("adults") or 0,
            "children": guest_counts.get("children") or room_stay.get("childCount") or room_stay.get("children") or 0,
        },
        "transport": {
            "eta": _first_text(
                expected_times.get("reservationExpectedArrivalTime")
                if movement == "Arrivals"
                else expected_times.get("reservationExpectedDepartureTime")
            ),
            "flight": "",
            "transfer": "None",
        },
        "document": {"status": "not_generated"},
        "communication": {"status": "ready"},
    }


def _load_ohip_guests(
    client_code: str,
    arrival_from: date,
    arrival_to: date,
    departure_from: date,
    departure_to: date,
) -> list[dict[str, Any]]:
    client_config = load_client_config(client_code)
    client = OhipClient(load_ohip_config(client_config))

    def search_all(search_type: str, start_date: date, end_date: date) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        page_size = 200
        while len(records) < 5000:
            result = client.search_reservations(
                search_type=search_type,
                start_date=start_date,
                end_date=end_date,
                limit=page_size,
                offset=len(records),
            )
            records.extend(result.records)
            if len(result.records) < page_size:
                break
        return records

    arrivals = search_all("Arrival", arrival_from, arrival_to)
    departures = search_all("Departure", departure_from, departure_to)
    guests = [map_ohip_reservation(record, "Arrivals") for record in arrivals]
    guests.extend(
        map_ohip_reservation(record, "Departures") for record in departures
    )
    return guests


@st.cache_data(show_spinner=False, ttl=300)
def load_guests(
    client_code: str,
    arrival_from: date | None = None,
    arrival_to: date | None = None,
    departure_from: date | None = None,
    departure_to: date | None = None,
) -> list[dict[str, Any]]:
    config = load_client_config(client_code)
    provider = str(config.get("client", {}).get("data_provider") or "demo").lower()
    if provider != "ohip":
        return _load_demo_guests(client_code)

    default_date = date.today() + timedelta(days=1)
    return _load_ohip_guests(
        client_code,
        arrival_from or default_date,
        arrival_to or arrival_from or default_date,
        departure_from or default_date,
        departure_to or departure_from or default_date,
    )


@st.cache_data(show_spinner=False, ttl=3600)
def load_room_type_descriptions(client_code: str) -> dict[str, str]:
    config = load_client_config(client_code)
    client = OhipClient(load_ohip_config(config))
    return client.get_room_type_descriptions()


def _parse_guest_date(value: Any) -> date | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value

    text = str(value).strip()
    for date_format in DATE_FORMATS:
        try:
            return datetime.strptime(text, date_format).date()
        except ValueError:
            continue
    return None


def filter_guests_by_stay_dates(
    guests: list[dict[str, Any]],
    arrival_from: date,
    arrival_to: date,
    departure_from: date,
    departure_to: date,
) -> list[dict[str, Any]]:
    filtered: list[dict[str, Any]] = []

    for guest in guests:
        movement = guest.get("movement")
        stay = guest.get("stay", {})

        if movement == "Arrivals":
            movement_date = _parse_guest_date(stay.get("arrival_date"))
            if movement_date and arrival_from <= movement_date <= arrival_to:
                filtered.append(guest)

        elif movement == "Departures":
            movement_date = _parse_guest_date(stay.get("departure_date"))
            if movement_date and departure_from <= movement_date <= departure_to:
                filtered.append(guest)

    return filtered


def get_guest_by_id(
    guests: list[dict[str, Any]],
    guest_id: str | None,
) -> dict[str, Any] | None:
    if guest_id is None:
        return None

    return next((guest for guest in guests if guest["id"] == guest_id), None)


def filter_confirmations_by_arrival_date(guests: list[dict[str, Any]], selected_date: date) -> list[dict[str, Any]]:
    return [g for g in guests if str(g.get("reservation_status", "RESERVED")).upper() != "CANCELLED" and _parse_guest_date(g.get("stay", {}).get("arrival_date")) == selected_date]


def filter_cancellations_by_date(guests: list[dict[str, Any]], selected_date: date) -> list[dict[str, Any]]:
    return [g for g in guests if str(g.get("reservation_status", "")).upper() == "CANCELLED" and _parse_guest_date(g.get("cancellation_date")) == selected_date]


def get_available_confirmation_dates(guests: list[dict[str, Any]]) -> list[date]:
    values = {_parse_guest_date(g.get("stay", {}).get("arrival_date")) for g in guests if str(g.get("reservation_status", "RESERVED")).upper() != "CANCELLED"}
    return sorted(value for value in values if value is not None)


def get_available_cancellation_dates(guests: list[dict[str, Any]]) -> list[date]:
    values = {_parse_guest_date(g.get("cancellation_date")) for g in guests if str(g.get("reservation_status", "")).upper() == "CANCELLED"}
    return sorted(value for value in values if value is not None)
