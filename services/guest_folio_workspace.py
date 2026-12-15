"""Pure, privacy-minimal saved reservation/account projections. No OHIP or writes."""
from datetime import date, datetime, timezone
from decimal import Decimal

from services.guest_billing import observed_money
from services.guest_folios_ohip import FolioError
from services.guest_folios_models import CURRENCY_CODES

DETAILED = "Detailed Folio (1)"
ARRANGEMENT = "Arrangement Summary per Day (4)"
FOLIO_TYPES = (DETAILED, ARRANGEMENT)
from services.folio_arrangements import GAP as ARRANGEMENT_GAP



def stamp(snapshot):
    value = datetime.fromisoformat(snapshot["saved_at"].replace("Z", "+00:00"))
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value,
            snapshot["idempotency_key"])


def assert_scope(snapshot, hotel):
    b = snapshot["batch"]
    if (snapshot["hotel_id"] != hotel or b["hotel_id"] != hotel
            or snapshot["reservation_id"] != b["reservation_id"]
            or snapshot["confirmation"] != b["confirmation"]
            or snapshot["idempotency_key"] != b["idempotency_key"]):
        raise FolioError("Saved reservation scope mismatch.")


def reservation_results(snapshots, hotel, *, confirmation=None, departure=None, last_name=None, room=None):
    """One result per confirmation/reservation, independent of window/version."""
    latest = {}
    for s in sorted(snapshots, key=stamp, reverse=True):
        assert_scope(s, hotel)
        latest.setdefault((s["confirmation"], s["reservation_id"]), s)
    result = []
    for s in latest.values():
        info = reservation_info(s)
        if confirmation and s["confirmation"] != confirmation:
            continue
        if departure is not None and info["Departure"] != departure.isoformat():
            continue
        guest = s['batch'].get('reservation_original', {}).get('reservationGuest', {})
        guest = guest if isinstance(guest, dict) else {}
        if last_name and (guest.get('guestRestricted') is not False or guest.get('anonymization')
                          or not str(guest.get('surname') or '').casefold().startswith(last_name.strip().casefold())):
            continue
        if room and (info['Room'] or '').strip() != room.strip():
            continue
        result.append(s)
    return result


def safe_date(value):
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def explicit_money(value):
    """No inference from ledger currency, window balance or Observed Net."""
    try:
        if isinstance(value, dict) and isinstance(value.get("amount"), (str, int, Decimal)) and not isinstance(value.get("amount"), bool):
            return observed_money(value)
    except (FolioError, ValueError, ArithmeticError):
        pass
    return None


def display_money(value):
    from services.billing_statement_pdf import amount_text
    return "Not available" if value is None else value.currency + " " + amount_text(value)


def status_label(status):
    return {"CheckedIn": "Checked In", "InHouse": "Checked In", "CheckedOut": "Checked Out",
            "DueOut": "Due Out", "Cancelled": "Cancelled"}.get(status, status or "Not available")


def reservation_info(snapshot):
    b = snapshot["batch"]
    raw = b.get("reservation_original", {})
    stay = raw.get("roomStay", {})
    stay = stay if isinstance(stay, dict) else {}
    guest = raw.get("reservationGuest", {})
    name = None
    if isinstance(guest, dict) and guest.get("guestRestricted") is False and not guest.get("anonymization"):
        parts = [guest.get("givenName"), guest.get("surname")]
        name = " ".join(v.strip() for v in parts if isinstance(v, str) and v.strip()) or None
    balance = explicit_money(stay.get("balance"))
    ledger_currencies = sorted({value["currency"] for t in b.get("window", {}).get("transactions", [])
        for value in (t.get("debit"), t.get("credit"))
        if isinstance(value, dict) and value.get("currency") in CURRENCY_CODES})
    return {"Guest": name or "Not available", "Confirmation": snapshot["confirmation"],
            "Room": str(stay["roomId"]) if isinstance(stay.get("roomId"), (str, int)) and not isinstance(stay.get("roomId"), bool) else None,
            "Arrival": safe_date(stay.get("arrivalDate")), "Departure": safe_date(stay.get("departureDate")),
            "Reservation Status": status_label(b.get("reservation_status")),
            "Account Balance (OPERA)": display_money(balance),
            "Currency": balance.currency if balance else ", ".join(ledger_currencies) or "Not available"}


def window_versions(snapshots, hotel, reservation_id, *, confirmation=None):
    """Partition versions by window; never combine transactions from captures."""
    result = {}
    for s in sorted(snapshots, key=stamp, reverse=True):
        assert_scope(s, hotel)
        if (s["reservation_id"] != reservation_id
                or confirmation is not None and s["confirmation"] != confirmation):
            continue
        number = s["batch"]["window_number"]
        if type(number) is not int or number < 1:
            raise FolioError("Invalid saved billing window.")
        result.setdefault(number, []).append(s)
    return dict(sorted(result.items()))


def folio_window_label(model):
    """Only authoritative saved folio IDs; no guest/internal role inference."""
    folios = sorted({t.folio_id for t in model.window.transactions if t.folio_id})
    label = "Folio / Window " + str(model.window.number)
    if folios:
        label += " | Folio " + ", ".join(folios)
    return (label + " — " + str(len(model.window.transactions)) + " postings — "
            + model.window.status.value)


def require_folio_type(folio_type, statement=None):
    if folio_type == ARRANGEMENT and statement is not None:
        from services.folio_arrangements import arrangement_unavailable_reason
        reason = arrangement_unavailable_reason(statement)
        if reason is not None:
            raise FolioError(reason)
        return
    if folio_type != DETAILED:
        raise FolioError(ARRANGEMENT_GAP if folio_type == ARRANGEMENT else "Unsupported folio type.")


def saved_folio_number(snapshot):
    """Saved identifiers for this exact window/version only."""
    batch = snapshot['batch']
    numbers = batch.get('folio_numbers') if snapshot.get('_metadata') else {
        t.get('folio_id') for t in batch['window'].get('transactions', []) if t.get('folio_id')}
    return ', '.join(sorted(set(numbers or []))) or '—'


def saved_folio_label(snapshot):
    return f"Folio {saved_folio_number(snapshot)} · Window {snapshot['batch']['window_number']}"
