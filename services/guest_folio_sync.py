"""Worker preparation only. No scheduler, UI controls or implicit persistence."""
from dataclasses import asdict
import hashlib
import json

from services.guest_billing import BillingService, Integrity
from services.guest_folio_store import CaptureReader, wire, prepare_sync
from services.guest_folios_ohip import FolioError, internal_id


def prepare_reservation_windows(reader, confirmation, *, period=None, payees=False):
    """One reservation GET + one all-window GET using existing integration.

    Return separate v1 batches compatible with gf_save_batch; do not save here.
    Omitting windowNo broadens the existing GET, never a normal UI action.
    A returned set is observed inventory, not proof of every historical window.
    """
    captured = CaptureReader(reader)
    rows = captured.search(confirmation=confirmation)
    if len(rows) != 1:
        raise FolioError("A unique reservation is required.")
    row = rows[0]
    if row.get("hotelId") != reader.access.hotel_id:
        raise FolioError("Reservation hotel mismatch.")
    status = row.get("reservationStatus")
    if status is None and isinstance(row.get("roomStay"), dict):
        status = row["roomStay"].get("reservationStatus")
    status = "CheckedIn" if status == "InHouse" else status
    if status not in ("CheckedIn", "CheckedOut"):
        raise FolioError("Reservation status is unsupported by the current storage contract.")
    rid = internal_id(row)
    windows = BillingService(captured).page(rid, selected=None, alternative=True, period=period)
    if not captured.pages or not windows:
        raise FolioError("No accessible windows retrieved.",
                         subcategory="no_accessible_windows", capture_endpoint="transactions")
    if any(w.confidential or w.status is Integrity.UNAVAILABLE for w in windows):
        raise FolioError("Restricted or unavailable window cannot be archived.",
                         subcategory="window_unavailable", capture_endpoint="transactions")
    if payees:
        from urllib.parse import quote
        # One reservation-scoped metadata GET, not one call per window. Keep the
        # raw configured payees in canonical JSON provenance, separate from the
        # normalized ledger. Normal UI/PDF reads never invoke this worker helper.
        payload = captured.get('/csh/v1/hotels/SANDYL/reservations/' + quote(rid, safe='') + '/folios',
            [('fetchInstructions', 'Reservation'), ('fetchInstructions', 'Payee'),
             ('summaryOnly', 'true'), ('guestPayOnly', 'false'), ('includeFolioHistory', 'false'),
             ('reservationBalanceOnly', 'false'), ('limit', 20), ('offset', 0)])
        infos = payload.get('reservationFolioInformation', [])
        for info in infos if isinstance(infos, list) else [infos]:
            identity = info.get('reservationInfo', {})
            if identity.get('hotelId') != reader.access.hotel_id or internal_id(identity) != rid:
                raise FolioError('Payee capture scope mismatch.',
                                 subcategory='payee_scope_mismatch', capture_endpoint='reservation_folios')
    batches = []
    for w in windows:
        if any((t.hotel_id, t.reservation_id, t.window) != (reader.access.hotel_id, rid, w.number) for t in w.transactions):
            raise FolioError("Transaction scope mismatch.",
                         subcategory="window_identity_mismatch", capture_endpoint="transactions")
        batch = wire({"version": 1, "hotel_id": reader.access.hotel_id, "reservation_id": rid,
            "confirmation": confirmation, "reservation_status": status, "reservation_original": row,
            "window_number": w.number, "window": asdict(w), "pages": captured.pages,
            "source": "OHIP", "normalizer": "guest_billing/v1"})
        identity = {**batch, "pages": [{k:v for k,v in p.items() if k != "observed_at"} for p in batch["pages"]]}
        batch["idempotency_key"] = hashlib.sha256(json.dumps(identity, sort_keys=True,
            separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        batches.append(batch)
    return batches


class SyncFailure(Exception):
    def __init__(self, stage):
        self.stage = stage


def synchronize(repository, reader_factory, confirmation, number):
    """One source capture and one save; never retry an uncertain write implicitly."""
    reader = None
    try:
        reader = reader_factory()
        batch = prepare_arrangement_reservation_windows(
            reader, confirmation, window_number=number)[0]
    except Exception:
        raise SyncFailure("ohip") from None
    finally:
        if reader is not None:
            reader.client.clear_access_token()
            reader.client.session.close()
    try:
        # Exact key lookup also handles versions outside the latest 20.
        reused = bool(repository.client.table("gf_snapshots").select("idempotency_key").eq(
            "hotel_id", repository.access.hotel_id).eq("idempotency_key", batch["idempotency_key"]
        ).execute().data)
        repository.save(batch)
    except Exception:
        raise SyncFailure("persistence") from None
    return batch["idempotency_key"], reused




class WindowSyncFailure(Exception):
    """Safe recovery evidence for separately committed window snapshots."""
    def __init__(self, stage, committed_keys=()):
        super().__init__("Window synchronization failed: " + stage)
        self.stage = stage
        self.committed_keys = tuple(committed_keys)


def synchronize_reservation_windows(repository, reader_factory, confirmation, *, period=None, arrangements=True):
    """Future external worker entry point; never imported/called by normal UI.

    Prepare all windows before any write, then use existing atomic per-window
    save. There is no cross-window transaction in the current schema. On an
    uncertain write, stop and report confirmed prior commits; never auto-retry.
    The caller owns scheduling, discovery, explicit write gate and credentials.
    """
    if not repository.writes_enabled:
        raise WindowSyncFailure("writes_disabled")
    reader = None
    try:
        reader = reader_factory()
        prepare = prepare_arrangement_reservation_windows if arrangements else prepare_reservation_windows
        batches = prepare(reader, confirmation, period=period)
    except Exception:
        raise WindowSyncFailure("ohip") from None
    finally:
        if reader is not None:
            try:
                reader.client.clear_access_token()
            finally:
                reader.client.session.close()
    keys = []
    for batch in batches:
        try:
            repository.save(batch)
        except Exception:
            raise WindowSyncFailure("persistence_outcome_uncertain", keys) from None
        keys.append(batch["idempotency_key"])
    return tuple(keys)


def prepare_arrangement_reservation_windows(reader, confirmation, *, period=None, window_number=None):
    """Worker entry point: one property config read plus existing source capture.

    Persist resulting batches with the existing repository.save/write gate.
    No scheduler and no writes in preparation. Old snapshots are never updated.
    Configuration describes capture time, never historical effective dates.
    """
    from services.folio_arrangements import capture_configuration, attach_configuration
    config = capture_configuration(reader)
    # Manual capture keeps its selected-window retrieval scope. Both entrypoints
    # bind the official configuration before persistence with the same identity.
    batches = ([prepare_sync(reader, confirmation, window_number, period=period)]
               if window_number is not None else
               prepare_reservation_windows(reader, confirmation, period=period, payees=True))
    return [attach_configuration(batch, config) for batch in batches]
