"""Pure adapter from a selected persisted folio version. No network or writes."""
from copy import deepcopy
from dataclasses import dataclass, fields
from datetime import date
from decimal import Decimal
import hashlib
import json

from services.guest_billing import BillingTransaction, BillingWindow, Integrity
from services.guest_folios_models import Money, ReservationRef, ReservationSummary
from services.guest_folios_ohip import FolioError


@dataclass(frozen=True, repr=False)
class StoredStatement:
    reservation: ReservationSummary
    window: BillingWindow
    reservation_status: str
    saved_at: str
    last_sync: str | None
    fingerprint: str
    arrangement_config: dict | None = None
    folio_style: int = 1
    # Read-only metadata recovered from immutable raw pages, never persisted back.
    # None means invalid/ambiguous evidence: Detailed remains usable, Type 4 fails.
    check_numbers: tuple | None = ()
    bill_to_name: str | None = None

    @property
    def title(self):
        if self.window.status is Integrity.COMPLETE:
            return "Guest Billing Statement"
        if self.window.status is Integrity.INCONSISTENT:
            return "Diagnostic Billing Copy"
        return "Interim Guest Statement" if self.reservation_status == "CheckedIn" else "Incomplete Billing Statement"


def _money(value):
    if value is None:
        return None
    if not isinstance(value.get("amount"), str):
        raise FolioError("Stored decimal amount must be exact text.")
    return Money(Decimal(value["amount"]), value["currency"])


def _date(value):
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _stored_check_numbers(batch, transactions):
    """Join check-bearing raw postings to their exact normalized occurrence.

    Missing/null/blank checks do not create associations. No reference fallback,
    reparsing of the financial ledger, or modification of historical batch JSON.
    """
    from services.guest_billing import normalize_transaction
    from services.guest_folios_ohip import internal_id
    by_id = {t.transaction_id: t for t in transactions}
    checks, seen = [], set()
    try:
        for page in batch.get('pages', []):
            info = page.get('payload', {}).get('reservationFolioInformation', [])
            for reservation in info if isinstance(info, list) else [info]:
                for window in reservation.get('folioWindows', []):
                    # Captured responses can contain several windows; only the
                    # selected window contributed to this immutable ledger.
                    if window.get('folioWindowNo') != batch['window_number']:
                        continue
                    for folio in window.get('folios', []):
                        for posting in folio.get('postings', []):
                            check = posting.get('checkNo')
                            if check is None or isinstance(check, str) and not check.strip():
                                continue
                            if not isinstance(check, str):
                                raise ValueError('Invalid check association')
                            identity = reservation.get('reservationInfo', {})
                            if (identity.get('hotelId') != batch['hotel_id']
                                    or internal_id(identity) != batch['reservation_id']
                                    or window['folioWindowNo'] != batch['window_number']):
                                raise ValueError('Invalid check scope')
                            raw = normalize_transaction(posting, folio, batch['reservation_id'], window['folioWindowNo'])
                            if raw.transaction_id in seen or by_id.get(raw.transaction_id) != raw:
                                raise ValueError('Check evidence differs from stored occurrence')
                            seen.add(raw.transaction_id)
                            checks.append((raw.transaction_id, check))
        return tuple(checks)
    except (KeyError, TypeError, AttributeError, ValueError, ArithmeticError, FolioError):
        return None


def selected_statement(snapshot, detail, number, access):
    """Require stored projections to match the immutable batch, including order.

    No ledger replacement or latest-version lookup. Make owned typed copies so
    rendering cannot mutate stored data. Check metadata is verified separately
    against matching raw occurrences without changing the normalized ledger.
    """
    hotel = snapshot["hotel_id"]
    batch = snapshot["batch"]
    if not access.permits(hotel) or hotel != batch["hotel_id"]:
        raise FolioError("Statement hotel access denied.")
    rid, key = snapshot["reservation_id"], snapshot["idempotency_key"]
    if (rid != batch["reservation_id"] or key != batch["idempotency_key"]
            or snapshot["confirmation"] != batch["confirmation"]
            or number != batch["window_number"]):
        raise FolioError("Selected snapshot scope mismatch.")
    if batch["reservation_status"] not in ("CheckedIn", "CheckedOut"):
        raise FolioError("Unsupported stored reservation status.")
    if not any(r.get("hotel_id") == hotel and r.get("reservation_id") == rid for r in detail["reservation"]):
        raise FolioError("Stored reservation is unavailable.")
    windows = [w for w in detail["windows"] if w["window_number"] == number]
    if len(windows) != 1:
        raise FolioError("A unique stored window is required.")
    stored = windows[0]
    evidence = batch["window"]
    if (stored["hotel_id"] != hotel or stored["idempotency_key"] != key
            or stored["evidence"] != evidence or stored["integrity"] != evidence["status"]
            or evidence["number"] != number or evidence["confidential"] is not False):
        raise FolioError("Stored window evidence mismatch or restricted window.")
    integrity = Integrity(stored["integrity"])
    if integrity not in (Integrity.COMPLETE, Integrity.PARTIAL, Integrity.INCONSISTENT):
        raise FolioError("Stored window is unavailable.")
    rows = sorted((t for t in detail["transactions"] if t["window_number"] == number), key=lambda t: t["ordinal"])
    if ([t["ordinal"] for t in rows] != list(range(1, len(rows) + 1))
            or [t["normalized"] for t in rows] != evidence["transactions"]):
        raise FolioError("Stored transaction projection is incomplete or differs from the snapshot.")
    transactions = []
    for item in rows:
        row = item["normalized"]
        if (item["hotel_id"] != hotel or item["idempotency_key"] != key
                or item["transaction_id"] != row["transaction_id"]
                or (row["hotel_id"], row["reservation_id"], row["window"]) != (hotel, rid, number)):
            raise FolioError("Stored transaction scope mismatch.")
        value = deepcopy(row)
        for name in ("debit", "credit", "posted", "tax"):
            value[name] = _money(value.get(name))
        value["signed_amount"] = Decimal(value["signed_amount"]) if value.get("signed_amount") is not None else None
        for name in ("source_ids", "amount_states"):
            value[name] = tuple(tuple(v) for v in value.get(name, ()))
        transactions.append(BillingTransaction(**{f.name: value[f.name] for f in fields(BillingTransaction) if f.name in value}))
    data = deepcopy(evidence)
    data["transactions"] = transactions
    data["balance"] = _money(data.get("balance"))
    data["reported_totals"] = {k: _money(v) for k, v in data.get("reported_totals", {}).items()}
    data["period"] = tuple(_date(v) for v in data["period"]) if data.get("period") else None
    data["status"] = integrity
    window = BillingWindow(**{f.name: data[f.name] for f in fields(BillingWindow) if f.name in data})
    # Additional validation can veto COMPLETE, but never promote or rewrite the
    # persisted integrity of a partial/inconsistent snapshot.
    checked = deepcopy(window).validate()
    if integrity is Integrity.COMPLETE and checked.status is not Integrity.COMPLETE:
        raise FolioError("Stored COMPLETE evidence failed validation.")
    stay = batch.get("reservation_original", {}).get("roomStay", {})
    stay = stay if isinstance(stay, dict) else {}
    room = stay.get("roomId")
    room = str(room).strip() if isinstance(room, (str, int)) and not isinstance(room, bool) else None
    from services.folio_payee import billing_recipient, guest_name
    recipient, routed = billing_recipient(batch)
    reservation = ReservationSummary(ReservationRef(hotel, rid, batch["confirmation"]),
                                     guest_name=guest_name(batch), room=room or None,
                                     arrival=_date(stay.get("arrivalDate")), departure=_date(stay.get("departureDate")))
    identity = [access.subject_id, hotel, rid, batch["confirmation"], key, number, snapshot["saved_at"], detail.get("last_sync"),
                batch["reservation_status"], stay, evidence, [t["normalized"] for t in rows],
                reservation.guest_name, recipient, routed]
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    from services.folio_arrangements import stored_configuration
    return StoredStatement(reservation, window, batch["reservation_status"], snapshot["saved_at"],
                           detail.get("last_sync"), fingerprint, stored_configuration(batch),
                           check_numbers=_stored_check_numbers(batch, transactions),
                           bill_to_name=recipient if routed else None)
