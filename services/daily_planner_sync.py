from __future__ import annotations

from datetime import date, datetime
import re
from typing import Any

from core.config import load_client_config
from services.database import get_supabase
from services.guest_service import map_ohip_reservation
from services.guest_transportation_service import (
    map_ohip_transportation_reservation,
)
from services.ohip_client import OhipClient, OhipError
from services.ohip_config import load_ohip_config


MOVEMENTS = ("Arrival", "Departure", "InHouse")
SEARCH_MOVEMENTS = ("Arrival", "Departure", "CheckedOut", "InHouse")


def _is_occupancy_room(room_no: Any, client_code: str) -> bool:
    value = str(room_no or "").strip()
    if client_code == "sandy_lane":
        return re.fullmatch(r"\d{3}", value) is not None
    return bool(value)


def _mapping(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        return next((item for item in value if isinstance(item, dict)), {})
    return {}


def _text(*values: Any) -> str:
    for value in values:
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _time_text(value: Any) -> str | None:
    text = _text(value)
    if not text:
        return None
    time_part = text.rsplit("T", 1)[-1].rsplit(" ", 1)[-1]
    pieces = time_part.split(":")
    if len(pieces) < 2:
        return None
    return f"{pieces[0][-2:]}:{pieces[1][:2]}"


def _flight_number(carrier: Any, transport_number: Any) -> str | None:
    carrier_text = re.sub(r"\s+", "", _text(carrier).upper())
    transport_text = re.sub(r"\s+", "", _text(transport_number).upper())
    if not carrier_text:
        return None
    if re.search(r"\d", carrier_text):
        return carrier_text
    if transport_text.isdigit():
        return f"{carrier_text}{transport_text}"
    return carrier_text


def _reservation_id(record: dict[str, Any]) -> str:
    identifiers = record.get("reservationIdList") or []
    if isinstance(identifiers, dict):
        identifiers = identifiers.get("reservationId") or identifiers.get("ids") or []
    if isinstance(identifiers, list):
        for identifier in identifiers:
            if not isinstance(identifier, dict):
                continue
            if str(identifier.get("type") or "").casefold() == "reservation":
                value = _text(identifier.get("id"), identifier.get("value"))
                if value:
                    return value
    return _text(record.get("reservationId"), record.get("id"))


def _primary_guest(record: dict[str, Any]) -> dict[str, Any]:
    guests = record.get("reservationGuests") or []
    if isinstance(guests, dict):
        guests = guests.get("reservationGuest") or guests.get("guest") or guests
    if isinstance(guests, list):
        primary = next(
            (
                item
                for item in guests
                if isinstance(item, dict)
                and str(item.get("primary") or "").casefold() == "true"
            ),
            None,
        )
        return dict(primary or _mapping(guests))
    if isinstance(guests, dict):
        return dict(guests)
    return _mapping(record.get("reservationGuest"))


def _profile(record: dict[str, Any]) -> dict[str, Any]:
    guest = _primary_guest(record)
    profile_info = _mapping(guest.get("profileInfo"))
    return _mapping(profile_info.get("profile") or guest.get("profile"))


def _profile_id(record: dict[str, Any]) -> str:
    guest = _primary_guest(record)
    profile_info = _mapping(guest.get("profileInfo"))
    profile = _mapping(profile_info.get("profile") or guest.get("profile"))
    candidates = (
        profile_info.get("profileIdList"),
        profile.get("profileIdList"),
        guest.get("profileIdList"),
    )
    for identifiers in candidates:
        if isinstance(identifiers, dict):
            identifiers = (
                identifiers.get("profileId")
                or identifiers.get("ids")
                or [identifiers]
            )
        if not isinstance(identifiers, list):
            continue
        profile_identifier = next(
            (
                item
                for item in identifiers
                if isinstance(item, dict)
                and str(item.get("type") or "").casefold() == "profile"
            ),
            None,
        )
        identifier = profile_identifier or next(
            (item for item in identifiers if isinstance(item, dict)), None
        )
        if identifier:
            value = _text(identifier.get("id"), identifier.get("value"))
            if value:
                return value
    return _text(
        profile_info.get("profileId"),
        profile.get("profileId"),
        guest.get("profileId"),
    )


def _name_with_title(name: str, *profiles: dict[str, Any]) -> str:
    title = _text(
        *(profile.get(field) for profile in profiles for field in ("nameTitle", "title", "salutation"))
    )
    if not name or not title or name.casefold().startswith(f"{title.casefold()} "):
        return name
    return f"{title} {name}"


def _reservation_guest_title(guest: dict[str, Any], name: str) -> str:
    profile_info = _mapping(guest.get("profileInfo"))
    profile = _mapping(profile_info.get("profile") or guest.get("profile"))
    customer = _mapping(profile.get("customer") or profile.get("individual"))
    person_name = _mapping(customer.get("personName"))
    return _name_with_title(name, person_name, guest, customer)


def _accompanying_guest_names(record: dict[str, Any]) -> list[str]:
    """Return the Accompanying Profiles attached to an OHIP reservation."""
    names: list[str] = []
    seen: set[str] = set()

    def remember(name: str) -> None:
        key = re.sub(r"\s+", " ", name).strip().casefold()
        if name and key not in seen:
            seen.add(key)
            names.append(name)

    def visit(value: Any, accompanying_context: bool = False) -> None:
        if isinstance(value, list):
            for item in value:
                visit(item, accompanying_context)
            return
        if not isinstance(value, dict):
            return

        if accompanying_context:
            name = _text(
                value.get("fullName"),
                value.get("alternateFullName"),
                " ".join(
                    part
                    for part in (
                        _text(value.get("firstName"), value.get("givenName")),
                        _text(value.get("lastName"), value.get("surname")),
                    )
                    if part
                ),
            )
            remember(_reservation_guest_title(value, name))

        for field, child in value.items():
            visit(child, accompanying_context or "accompan" in str(field).casefold())

    # Depending on the OPERA Cloud patch level, Accompanying Profiles can be
    # returned as Guest-type attachedProfiles instead of accompanyGuests.
    attached_profiles = record.get("attachedProfiles") or []
    if isinstance(attached_profiles, dict):
        attached_profiles = (
            attached_profiles.get("attachedProfile")
            or attached_profiles.get("profile")
            or [attached_profiles]
        )
    if isinstance(attached_profiles, list):
        for attached in attached_profiles:
            if not isinstance(attached, dict):
                continue
            if _text(attached.get("reservationProfileType")).casefold() != "guest":
                continue
            remember(_reservation_guest_title(attached, _text(attached.get("name"), attached.get("fullName"))))

    # On Sandy Lane's OHIP tenant, selected Accompanying Profiles are returned
    # as additional reservationGuests.  sharedGuests represents room shares
    # instead, so using it here repeats the other reservation holder and omits
    # the actual accompanying passengers.
    reservation_guests = record.get("reservationGuests") or []
    if isinstance(reservation_guests, dict):
        reservation_guests = (
            reservation_guests.get("reservationGuest")
            or reservation_guests.get("guest")
            or [reservation_guests]
        )
    if isinstance(reservation_guests, list):
        for reservation_guest in reservation_guests:
            if not isinstance(reservation_guest, dict):
                continue
            profile_info = _mapping(reservation_guest.get("profileInfo"))
            profile = _mapping(
                profile_info.get("profile") or reservation_guest.get("profile")
            )
            customer = _mapping(profile.get("customer") or profile.get("individual"))
            person_name = _mapping(customer.get("personName"))
            remember(
                _reservation_guest_title(
                    reservation_guest,
                    _text(
                        reservation_guest.get("fullName"),
                        person_name.get("fullName"),
                        " ".join(
                            part
                            for part in (
                                _text(
                                    reservation_guest.get("firstName"),
                                    reservation_guest.get("givenName"),
                                    person_name.get("givenName"),
                                    person_name.get("firstName"),
                                ),
                                _text(
                                    reservation_guest.get("lastName"),
                                    reservation_guest.get("surname"),
                                    person_name.get("surname"),
                                    person_name.get("lastName"),
                                ),
                            )
                            if part
                        ),
                    ),
                )
            )

    visit(record)
    return names


def _birth_date(record: dict[str, Any]) -> str | None:
    guest = _primary_guest(record)
    profile = _profile(record)
    customer = _mapping(profile.get("customer") or profile.get("individual"))
    value = _text(
        guest.get("birthDate"),
        customer.get("birthDate"),
        profile.get("birthDate"),
    )
    return value[:10] or None


def _normalized_date(value: Any) -> str:
    text = _text(value)[:10]
    if not text:
        return ""
    for pattern in ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, pattern).date().isoformat()
        except ValueError:
            continue
    return ""


def _stay_anniversary_date(record: dict[str, Any]) -> str:
    """Read the Stay Details anniversary stored by Sandy Lane in UDFD01."""

    def visit(value: Any) -> str:
        if isinstance(value, list):
            for item in value:
                result = visit(item)
                if result:
                    return result
            return ""
        if not isinstance(value, dict):
            return ""

        for key, child in value.items():
            normalized_key = re.sub(r"[^a-z0-9]", "", str(key).casefold())
            if normalized_key in {"udfd01", "studfd01", "udfdate01"}:
                result = _normalized_date(child)
                if result:
                    return result

        field_code = _text(
            value.get("fieldName"),
            value.get("name"),
            value.get("code"),
            value.get("fieldCode"),
        )
        if re.sub(r"[^a-z0-9]", "", field_code.casefold()) in {
            "udfd01",
            "studfd01",
            "udfdate01",
        }:
            result = _normalized_date(
                _text(
                    value.get("dateValue"),
                    value.get("value"),
                    value.get("fieldValue"),
                )
            )
            if result:
                return result

        for child in value.values():
            result = visit(child)
            if result:
                return result
        return ""

    return visit(record)


def _profile_celebrations(record: dict[str, Any]) -> list[dict[str, str]]:
    """Return birthday/anniversary dates for every guest profile on the stay."""
    profiles: list[dict[str, Any]] = []

    reservation_guests = record.get("reservationGuests") or []
    if isinstance(reservation_guests, dict):
        reservation_guests = (
            reservation_guests.get("reservationGuest")
            or reservation_guests.get("guest")
            or [reservation_guests]
        )
    if isinstance(reservation_guests, list):
        profiles.extend(item for item in reservation_guests if isinstance(item, dict))

    singular_guest = record.get("reservationGuest")
    if isinstance(singular_guest, dict):
        profiles.append(singular_guest)

    attached_profiles = record.get("attachedProfiles") or []
    if isinstance(attached_profiles, dict):
        attached_profiles = (
            attached_profiles.get("attachedProfile")
            or attached_profiles.get("profile")
            or [attached_profiles]
        )
    if isinstance(attached_profiles, list):
        profiles.extend(
            item
            for item in attached_profiles
            if isinstance(item, dict)
            and _text(item.get("reservationProfileType")).casefold() in {"", "guest"}
        )

    # Some OPERA Cloud versions nest selected profiles below accompanyGuests.
    def collect_accompanying(value: Any, accompanying: bool = False) -> None:
        if isinstance(value, list):
            for item in value:
                collect_accompanying(item, accompanying)
            return
        if not isinstance(value, dict):
            return
        if accompanying:
            profiles.append(value)
        for key, child in value.items():
            collect_accompanying(child, accompanying or "accompan" in str(key).casefold())

    collect_accompanying(record)

    def identity(guest: dict[str, Any]) -> tuple[str, str, str]:
        profile_info = _mapping(guest.get("profileInfo"))
        profile = _mapping(profile_info.get("profile") or guest.get("profile"))
        customer = _mapping(profile.get("customer") or profile.get("individual"))
        person_name = _mapping(customer.get("personName"))
        first_names = _text(
            guest.get("firstName"),
            guest.get("givenName"),
            person_name.get("givenName"),
            person_name.get("firstName"),
        )
        last_name = _text(
            guest.get("lastName"),
            guest.get("surname"),
            person_name.get("surname"),
            person_name.get("lastName"),
        )
        full_name = _text(
            guest.get("fullName"),
            guest.get("name"),
            person_name.get("fullName"),
            " ".join(part for part in (first_names, last_name) if part),
        )
        if full_name and not first_names and not last_name:
            name_parts = full_name.rsplit(" ", 1)
            first_names = name_parts[0]
            last_name = name_parts[1] if len(name_parts) > 1 else name_parts[0]
        return _reservation_guest_title(guest, full_name), last_name, first_names

    celebrations: list[dict[str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for guest in profiles:
        profile_info = _mapping(guest.get("profileInfo"))
        profile = _mapping(profile_info.get("profile") or guest.get("profile"))
        customer = _mapping(profile.get("customer") or profile.get("individual"))

        full_name, last_name, first_names = identity(guest)
        if not full_name:
            continue

        detail_nodes = [
            guest,
            profile_info,
            profile,
            customer,
            _mapping(profile.get("profileDetails")),
            _mapping(customer.get("profileDetails")),
        ]
        birthday = _text(
            *(node.get("birthDate") or node.get("dateOfBirth") for node in detail_nodes)
        )[:10]
        for celebration, celebration_date in (("BIRTHDAY", birthday),):
            if not celebration_date:
                continue
            key = (full_name.casefold(), celebration, celebration_date)
            if key in seen:
                continue
            seen.add(key)
            celebrations.append(
                {
                    "guest_name": full_name,
                    "last_name": last_name,
                    "first_names": first_names,
                    "celebration": celebration,
                    "celebration_date": celebration_date,
                    "remarks": "",
                }
            )

    anniversary_date = _stay_anniversary_date(record)
    if anniversary_date:
        primary_name, primary_last_name, primary_first_names = identity(
            _primary_guest(record)
        )
        if primary_name:
            key = (primary_name.casefold(), "ANNIVERSARY", anniversary_date)
            if key not in seen:
                celebrations.append(
                    {
                        "guest_name": primary_name,
                        "last_name": primary_last_name,
                        "first_names": primary_first_names,
                        "celebration": "ANNIVERSARY",
                        "celebration_date": anniversary_date,
                        "remarks": "",
                    }
                )
    return celebrations


def _rate_code(record: dict[str, Any]) -> str:
    room_stay = _mapping(record.get("roomStay"))
    rates = room_stay.get("roomRates") or []
    if isinstance(rates, dict):
        rates = rates.get("roomRate") or [rates]
    if not isinstance(rates, list):
        return ""
    return _text(
        *(
            item.get("ratePlanCode") or item.get("rateCode")
            for item in rates
            if isinstance(item, dict)
        )
    )


def _child_ages(record: dict[str, Any]) -> list[int]:
    room_stay = _mapping(record.get("roomStay"))
    guest_counts = _mapping(room_stay.get("guestCounts"))
    candidates = (
        guest_counts.get("childAges"),
        guest_counts.get("childrenAges"),
        room_stay.get("childAges"),
        room_stay.get("childrenAges"),
    )
    for candidate in candidates:
        if isinstance(candidate, dict):
            candidate = candidate.get("age") or candidate.get("ages") or []
        if isinstance(candidate, str):
            candidate = candidate.replace(",", "-").split("-")
        if not isinstance(candidate, list):
            continue
        ages: list[int] = []
        for item in candidate:
            if isinstance(item, dict):
                item = item.get("age")
            try:
                ages.append(int(item))
            except (TypeError, ValueError):
                continue
        if ages:
            return ages
    return []


def _previous_stays(record: dict[str, Any]) -> tuple[int | None, int | None]:
    profile = _profile(record)
    customer = _mapping(profile.get("customer") or profile.get("individual"))
    history = _mapping(
        record.get("_profileStayStatistics")
        or customer.get("stayStatistics")
        or profile.get("stayStatistics")
        or customer.get("stayHistory")
    )
    try:
        stays_value = history.get("numberOfStays")
        if stays_value is None:
            stays_value = history.get("totalStays")
        if stays_value is None:
            stays_value = history.get("stays")
        stays = int(stays_value) if stays_value is not None else None
    except (TypeError, ValueError):
        stays = None
    try:
        nights_value = history.get("numberOfNights")
        if nights_value is None:
            nights_value = history.get("roomNights")
        if nights_value is None:
            nights_value = history.get("nights")
        nights = int(nights_value) if nights_value is not None else None
    except (TypeError, ValueError):
        nights = None
    return stays, nights


def map_daily_planner_record(
    record: dict[str, Any],
    movement: str,
    *,
    client_code: str,
    business_date: date,
) -> dict[str, Any]:
    if movement not in MOVEMENTS:
        raise ValueError(f"Unsupported movement: {movement}")

    display_movement = (
        "Arrivals" if movement in {"Arrival", "InHouse"} else "Departures"
    )
    if movement in {"Arrival", "Departure"}:
        guest = map_ohip_transportation_reservation(record, movement)
        transport_guest = guest
    else:
        # OHIP returns the guest collection as ``reservationGuests`` for the
        # reservation-detail endpoint, while the common mapper expects the
        # selected primary guest in singular ``reservationGuest``. Normalize
        # it here so same-day arrivals already checked in keep their names.
        normalized_record = {
            **record,
            "reservationGuest": _primary_guest(record),
        }
        guest = map_ohip_reservation(normalized_record, display_movement)
        # The generic InHouse mapper intentionally focuses on stay/profile
        # fields and does not expose arrival transportation. Read the pickup
        # from the same hydrated reservation detail so a checked-in arrival
        # still retains its flight, time and transfer number.
        transport_guest = map_ohip_transportation_reservation(record, "Arrival")

    stay = guest.get("stay") or {}
    transport = transport_guest.get("transport") or {}
    reservation_id = _reservation_id(record)
    if not reservation_id:
        raise ValueError("OHIP reservation is missing its Reservation identifier")

    previous_stays, previous_nights = _previous_stays(record)
    ages = _child_ages(record)
    children = int(stay.get("children") or 0)
    room_stay = _mapping(record.get("roomStay"))
    expected_times = _mapping(room_stay.get("expectedTimes"))
    transport_required = transport.get("transportation_required") is True
    primary_name = _text(guest.get("full_name")) or "Unknown guest"
    titled_primary = _reservation_guest_title(_primary_guest(record), primary_name)
    display_names = [titled_primary]
    if movement in MOVEMENTS:
        primary_keys = {
            re.sub(r"\s+", " ", name).strip().casefold()
            for name in (primary_name, titled_primary)
        }
        display_names.extend(
            name
            for name in _accompanying_guest_names(record)
            if re.sub(r"\s+", " ", name).strip().casefold() not in primary_keys
        )
    return {
        "client_code": client_code,
        "business_date": business_date.isoformat(),
        "movement": movement,
        "reservation_id": reservation_id,
        "confirmation_no": _text(guest.get("confirmation_number")),
        "reservation_status": _text(guest.get("reservation_status")),
        "guest_name": " / ".join(display_names),
        "room_no": _text(guest.get("room")),
        "room_type": _text(guest.get("room_type")),
        "arrival_date": _text(stay.get("arrival_date")) or None,
        "departure_date": _text(stay.get("departure_date")) or None,
        "adults": int(stay.get("adults") or 0),
        "children": children,
        "child_ages": ages,
        "child_bucket_1": sum(age <= 3 for age in ages),
        "child_bucket_2": sum(4 <= age <= 12 for age in ages),
        "child_bucket_3": sum(13 <= age <= 17 for age in ages),
        "vip": _text(guest.get("vip_code"), guest.get("vip_level")),
        "market_code": _text(guest.get("market_code")),
        "source_code": _text(guest.get("source_code")),
        "rate_code": _rate_code(record),
        "previous_stays": previous_stays,
        "previous_nights": previous_nights,
        "birth_date": _birth_date(record),
        "celebrations": _profile_celebrations(record),
        "transport_direction": (
            "PICKUP" if movement in {"Arrival", "InHouse"} else "DROPOFF"
            if movement == "Departure"
            else None
        ) if transport_required else None,
        "transport_type": _text(transport.get("source_type")) or None,
        "transport_time": _text(transport.get("eta")) or None,
        "station_code": _text(
            transport.get("station"),
            transport.get("pickup_location"),
            transport.get("destination"),
        ) or None,
        "carrier_code": _flight_number(
            _text(transport.get("carrier"), transport.get("flight")),
            transport.get("transport_number"),
        ),
        "transport_code": _text(transport.get("transport_number")) or None,
        "transport_required": transport_required,
        "opera_notes": _text(transport.get("opera_notes"), transport.get("comments")) or None,
        "expected_arrival_time": _time_text(
            expected_times.get("reservationExpectedArrivalTime")
        ),
        "expected_departure_time": _time_text(
            expected_times.get("reservationExpectedDepartureTime")
        ),
    }


class DailyPlannerSource:
    def __init__(self, client: OhipClient) -> None:
        self.client = client

    def _search_all(self, movement: str, business_date: date) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        page_size = 200
        while len(records) < 5000:
            kwargs: dict[str, Any] = {
                "search_type": movement,
                "limit": page_size,
                "offset": len(records),
            }
            if movement in {"Arrival", "Departure", "CheckedOut"}:
                kwargs.update(start_date=business_date, end_date=business_date)
            result = self.client.search_reservations(**kwargs)
            records.extend(result.records)
            if len(result.records) < page_size:
                break
        return records

    def load(self, business_date: date) -> list[tuple[str, dict[str, Any]]]:
        details: dict[str, dict[str, Any]] = {}
        profile_totals: dict[str, tuple[int | None, int | None]] = {}
        statistics_attempted: set[str] = set()
        statistics_failures = 0
        missing_profile_ids = 0
        first_statistics_error = ""
        result: list[tuple[str, dict[str, Any]]] = []
        for search_movement in SEARCH_MOVEMENTS:
            # Checked-out reservations are still part of today's operational
            # departure list. Store them under Departure so the existing
            # database contract and Excel view remain unchanged.
            movement = (
                "Departure" if search_movement == "CheckedOut" else search_movement
            )
            for summary in self._search_all(search_movement, business_date):
                reservation_id = _reservation_id(summary)
                if not reservation_id:
                    continue
                if reservation_id not in details:
                    response = self.client.get_reservation(reservation_id)
                    details[reservation_id] = (
                        response.records[0] if response.records else summary
                    )
                detail = details[reservation_id]
                room_stay = _mapping(detail.get("roomStay"))
                is_today_arrival = (
                    _text(room_stay.get("arrivalDate"))[:10]
                    == business_date.isoformat()
                )
                if (
                    (movement == "Arrival" or is_today_arrival)
                    and _previous_stays(detail)[0] is None
                    and reservation_id not in statistics_attempted
                ):
                    statistics_attempted.add(reservation_id)
                    profile_id = _profile_id(detail)
                    if profile_id:
                        if profile_id not in profile_totals:
                            try:
                                profile_totals[profile_id] = (
                                    self.client.get_profile_stay_totals(
                                        profile_id, stay_to=business_date
                                    )
                                )
                            except (OhipError, AttributeError) as exc:
                                # Visits are optional enrichment. A CRM permission
                                # issue must not prevent reservations from syncing.
                                profile_totals[profile_id] = (None, None)
                                statistics_failures += 1
                                if not first_statistics_error:
                                    first_statistics_error = str(exc)
                        stays, nights = profile_totals[profile_id]
                        if stays is not None or nights is not None:
                            detail = {
                                **detail,
                                "_profileStayStatistics": {
                                    "totalStays": stays,
                                    "roomNights": nights,
                                },
                            }
                            details[reservation_id] = detail
                    else:
                        missing_profile_ids += 1
                result.append((movement, detail))
        if statistics_attempted:
            populated = sum(
                stays is not None for stays, _nights in profile_totals.values()
            )
            print(
                "OHIP profile statistics: "
                f"attempted={len(statistics_attempted)}, "
                f"profiles={len(profile_totals)}, populated={populated}, "
                f"missing_profile_ids={missing_profile_ids}, "
                f"failures={statistics_failures}."
            )
            if first_statistics_error:
                print(f"OHIP profile statistics first failure: {first_statistics_error}")
        return result


def build_daily_planner_rows(
    source: DailyPlannerSource,
    *,
    client_code: str,
    business_date: date,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for movement, record in source.load(business_date):
        row = map_daily_planner_record(
            record,
            movement,
            client_code=client_code,
            business_date=business_date,
        )
        if movement == "InHouse":
            try:
                arrival_date = datetime.fromisoformat(
                    str(row.get("arrival_date") or "")[:10]
                ).date()
                departure_date = datetime.fromisoformat(
                    str(row.get("departure_date") or "")[:10]
                ).date()
            except ValueError:
                continue
            # OHIP's InHouse search can return every reservation carrying the
            # status, including stale and future stays. Keep only reservations
            # that physically span the selected hotel business date. A guest
            # departing today remains in-house until the departure movement is
            # subtracted by the Daily Figures view.
            if not arrival_date <= business_date <= departure_date:
                continue
            # Posting masters and internal HOUSE accounts are returned by the
            # status search but do not occupy a guest room. Real guest, share,
            # complimentary, and house-use reservations have an assigned room.
            if not _is_occupancy_room(row.get("room_no"), client_code):
                continue
        if movement == "Departure" and not _is_occupancy_room(
            row.get("room_no"), client_code
        ):
            continue
        if movement == "Arrival":
            room_type = _text(row.get("room_type")).upper()
            room_no = _text(row.get("room_no"))
            if room_type == "PM" or room_no.startswith("9"):
                continue
        key = (movement, row["reservation_id"])
        if key not in seen:
            seen.add(key)
            rows.append(row)
    return rows


def sync_daily_planner(
    client_code: str = "sandy_lane",
    business_date: date | None = None,
    *,
    require_open_business_date: bool = False,
) -> dict[str, Any]:
    config = load_client_config(client_code)
    ohip = OhipClient(load_ohip_config(config))
    selected_date = business_date or ohip.get_business_date()
    if require_open_business_date and business_date is not None:
        open_date = ohip.get_business_date()
        if selected_date != open_date:
            raise ValueError(
                f"OPERA's open business date is {open_date:%d %b %Y}. "
                "Select that date to generate a new Excel."
            )
    source = DailyPlannerSource(ohip)
    rows = build_daily_planner_rows(
        source,
        client_code=client_code,
        business_date=selected_date,
    )
    response = get_supabase().rpc(
        "replace_ohip_daily_planner_snapshot",
        {
            "p_client_code": client_code,
            "p_business_date": selected_date.isoformat(),
            "p_rows": rows,
        },
    ).execute()
    payload = response.data or {}
    if isinstance(payload, list) and payload:
        payload = payload[0]
    return dict(payload) if isinstance(payload, dict) else {
        "client_code": client_code,
        "business_date": selected_date.isoformat(),
        "rows_loaded": len(rows),
    }
