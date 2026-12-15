"""Explicit OHIP reads and immutable Supabase batches. No scheduler or implicit writes."""
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from enum import Enum
import hashlib
import json
import time

from httpx import Client
from postgrest import APIError


# JSON projection deliberately excludes pages, transactions and configuration.
SEARCH_COLUMNS = ("hotel_id,idempotency_key,reservation_id,confirmation,saved_at,"
    "scope_hotel:batch->>hotel_id,scope_key:batch->>idempotency_key,"
    "scope_reservation:batch->>reservation_id,scope_confirmation:batch->>confirmation,"
    "room:batch->reservation_original->roomStay->roomId,"
    "arrival:batch->reservation_original->roomStay->arrivalDate,"
    "departure:batch->reservation_original->roomStay->departureDate,"
    "balance:batch->reservation_original->roomStay->balance,"
    "given_name:batch->reservation_original->reservationGuest->givenName,"
    "surname:batch->reservation_original->reservationGuest->surname,"
    "restricted:batch->reservation_original->reservationGuest->guestRestricted,"
    "anonymization:batch->reservation_original->reservationGuest->anonymization,"
    "reservation_status:batch->>reservation_status,"
    "window_number:batch->window_number,integrity:batch->window->>status,"
    "folio_windows:gf_windows(window_number,folio_refs:gf_transactions(folio_id:normalized->>folio_id))")


def search_snapshot(row):
    """Adapt server metadata to the existing privacy/scope checked projection."""
    return {**{k: row[k] for k in ('hotel_id', 'idempotency_key', 'reservation_id', 'confirmation', 'saved_at')},
        '_metadata': True, 'batch': {
            'hotel_id': row['scope_hotel'], 'idempotency_key': row['scope_key'],
            'reservation_id': row['scope_reservation'], 'confirmation': row['scope_confirmation'],
            'reservation_original': {
                'roomStay': {'roomId': row['room'], 'arrivalDate': row['arrival'],
                    'departureDate': row['departure'], 'balance': row['balance']},
                'reservationGuest': {'givenName': row['given_name'], 'surname': row['surname'],
                    'guestRestricted': row['restricted'], 'anonymization': row['anonymization']}},
            'reservation_status': row['reservation_status'],
            'window_number': row['window_number'], 'window': {'status': row['integrity']},
            'folio_numbers': sorted({ref['folio_id'] for window in row.get('folio_windows', [])
                if window['window_number'] == row['window_number']
                for ref in window.get('folio_refs', []) if ref.get('folio_id')})}}


def index_snapshot(row):
    """Narrow search row adapter; selected reservation history remains lazy."""
    snapshot = {k: row[k] for k in ('hotel_id', 'reservation_id', 'confirmation', 'idempotency_key', 'saved_at')}
    snapshot.update(_metadata=True, _match_reasons=[{
        1: 'Confirmation', 2: 'Folio', 3: 'Room', 4: 'Last Name', 5: 'Departure Date'
    }[row['match_rank']]], batch={
        **{k: snapshot[k] for k in ('hotel_id', 'reservation_id', 'confirmation', 'idempotency_key')},
        'window_number': row['window_number'], 'reservation_status': row['reservation_status'],
        'reservation_original': {
            'roomStay': {'roomId': row['room'], 'arrivalDate': row['arrival'], 'departureDate': row['departure']},
            'reservationGuest': {'givenName': row['given_name'], 'surname': row['surname'],
                                 'guestRestricted': False, 'anonymization': None}},
        'window': {}, 'folio_numbers': []})
    return snapshot


class _TimedSession:
    def __init__(self, session, remaining):
        self.session, self.remaining = session, remaining

    def request(self, *args, **kwargs):
        return self.session.request(*args, **kwargs, timeout=min(8.0, self.remaining))


def metadata_pages(query_factory, deadline, *, adapt=search_snapshot):
    rows = []
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Saved reservation search timed out. Press Search to retry.')
        query = query_factory().order('saved_at', desc=True).order('idempotency_key').range(len(rows), len(rows) + 999)
        # Per-request wrapper: never mutate the shared Supabase HTTP client.
        request = query.request
        request.session = _TimedSession(request.session, remaining)
        request.retry_enabled = False
        page = query.execute().data
        rows.extend(adapt(row) for row in page)
        if len(page) < 1000:
            return rows

from services.guest_billing import BillingService, Integrity
from services.guest_folios_ohip import FolioError, internal_id


def wire(value):
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Non-finite amount")
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {k: wire(v) for k, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [wire(v) for v in value]
    if isinstance(value, float):
        raise ValueError("Float payloads cannot be archived losslessly")
    return value


class CaptureReader:
    def __init__(self, reader):
        self.reader = reader
        self.pages = []

    def __getattr__(self, key):
        return getattr(self.reader, key)

    def get(self, path, params):
        payload = self.reader.get(path, params)
        info = payload.get("reservationFolioInformation", {})
        infos = info if isinstance(info, list) else [info]
        for item in infos:
            for window in item.get("folioWindows", []) if isinstance(item, dict) else []:
                if window.get("confidential", False) is not False:
                    raise FolioError("Restricted response cannot be archived.")
        self.pages.append({"path": path, "params": wire(params), "payload": wire(payload),
                           "observed_at": datetime.now(timezone.utc).isoformat()})
        return payload


class _PersistenceSession:
    """Capture the last HTTP status for one query before PostgREST discards it."""
    def __init__(self, session):
        self.session = session
        self.http_status = None

    def __getattr__(self, name):
        return getattr(self.session, name)

    def request(self, *args, **kwargs):
        response = self.session.request(*args, **kwargs)
        self.http_status = response.status_code
        return response


def _execute_persistence(query):
    request = getattr(query, 'request', None)
    session = getattr(request, 'session', None)
    if not isinstance(session, Client):
        return query.execute().data
    observer = _PersistenceSession(session)
    request.session = observer
    try:
        return query.execute().data
    except APIError as exc:
        exc.http_status = observer.http_status
        raise
    finally:
        request.session = session


class SupabaseFolioRepository:
    def __init__(self, client, access, *, writes_enabled=False):
        self.client, self.access, self.writes_enabled = client, access, writes_enabled

    def authorize(self, hotel):
        if not self.access.permits(hotel):
            raise FolioError("Stored folio access denied.")

    def save(self, batch):
        self.authorize(batch["hotel_id"])
        if not self.writes_enabled:
            raise FolioError("Folio writes are disabled pending migration/write approval.")
        # A lost response can follow a commit. Replaying can add an audit row.
        return _execute_persistence(self.client.rpc('gf_save_indexed_batch', {"batch": batch}))

    def plan(self, batch):
        """Read-only sanitized persistence decision; advisory under concurrency."""
        from services.folio_identity import CONTRACT, configuration_fingerprint, snapshot_key
        from services.folio_arrangements import stored_configuration
        self.authorize(batch['hotel_id'])
        if batch.get('identity_contract') != CONTRACT or stored_configuration(batch) is None:
            raise FolioError("A valid canonical capture is required.")
        config = _execute_persistence(self.client.table('gf_configuration_versions').select('content_fingerprint').eq(
            'hotel_id', batch['hotel_id']).eq('content_fingerprint', configuration_fingerprint(
                batch['arrangement_config'])).limit(1))
        snapshot = _execute_persistence(self.client.table('gf_snapshots').select('idempotency_key').eq(
            'hotel_id', batch['hotel_id']).eq('idempotency_key', snapshot_key(batch)).limit(1))
        return {'config': 'existing' if config else 'new',
                'snapshot': 'existing' if snapshot else 'new'}

    def load(self, hotel, confirmation):
        self.authorize(hotel)
        return self.client.table("gf_snapshots").select("*").eq(
            "hotel_id", hotel).eq("confirmation", confirmation).order(
            "saved_at", desc=True).limit(20).execute().data


    def history(self, hotel, confirmation, *, metadata=False):
        """All saved versions, newest first; no OHIP dependency or implicit sync."""
        self.authorize(hotel)
        if metadata:
            return metadata_pages(lambda: self.client.table('gf_snapshots').select(SEARCH_COLUMNS).eq(
                'hotel_id', hotel).eq('confirmation', confirmation), time.monotonic() + 15)
        result = []
        while True:
            rows = self.client.table("gf_snapshots").select("*").eq(
                "hotel_id", hotel).eq("confirmation", confirmation).order(
                "saved_at", desc=True).order("idempotency_key").range(
                len(result), len(result) + 99).execute().data
            result.extend(rows)
            if len(rows) < 100:
                return result

    def universal_search(self, hotel, text):
        return self._indexed_search(hotel, text=text, kind='universal')

    def _indexed_search(self, hotel, *, text=None, departure=None, kind):
        self.authorize(hotel)
        text = text.strip() if text is not None else None
        if kind != 'departure' and not text:
            raise ValueError('Enter a confirmation, folio, last name or room.')
        rows = self.client.rpc('gf_search_guest_folios', {
            'p_hotel': hotel, 'p_text': text,
            'p_departure': departure.isoformat() if departure is not None else None,
            'p_kind': kind, 'p_limit': 101}).execute().data
        if len(rows) > 100:
            raise ValueError('More than 100 reservations match. Refine the search.')
        return [index_snapshot(row) for row in rows]

    def search(self, hotel, *, confirmation=None, departure=None, last_name=None, room=None, folio=None):
        for kind, value in [('confirmation', confirmation), ('folio', folio),
                            ('room', room), ('last_name', last_name)]:
            if value:
                return self._indexed_search(hotel, text=value, kind=kind)
        if departure is not None:
            return self._indexed_search(hotel, departure=departure, kind='departure')
        raise ValueError('A search criterion is required.')

    def snapshot(self, hotel, metadata):
        """Hydrate exactly the user-selected immutable version."""
        self.authorize(hotel)
        from services.guest_folio_workspace import assert_scope
        assert_scope(metadata, hotel)
        rows = self.client.table('gf_snapshots').select('*').eq('hotel_id', hotel).eq(
            'idempotency_key', metadata['idempotency_key']).limit(1).execute().data
        if len(rows) != 1:
            raise FolioError('Saved statement is no longer accessible.')
        assert_scope(rows[0], hotel)
        if rows[0]['reservation_id'] != metadata['reservation_id'] or rows[0]['confirmation'] != metadata['confirmation']:
            raise FolioError('Saved reservation scope mismatch.')
        return rows[0]

    def details(self, hotel, snapshot):
        self.authorize(hotel)
        if snapshot["hotel_id"] != hotel:
            raise FolioError("Stored folio scope mismatch.")
        key = snapshot["idempotency_key"]
        def query(table):
            return self.client.table(table).select("*").eq("hotel_id", hotel).eq("idempotency_key", key)
        reservation = self.client.table("gf_reservations").select("*").eq(
            "hotel_id", hotel).eq("reservation_id", snapshot["reservation_id"]).execute().data
        windows = query("gf_windows").order("window_number").execute().data
        transactions = []
        while True:
            rows = query("gf_transactions").order("window_number").order("ordinal").range(
                len(transactions), len(transactions) + 499).execute().data
            transactions.extend(rows)
            if len(rows) < 500:
                break
        runs = query("gf_sync_runs").order("committed_at", desc=True).limit(1).execute().data
        return {"reservation": reservation, "windows": windows, "transactions": transactions,
                "last_sync": runs[0]["committed_at"] if runs else None}


def prepare_sync(reader, confirmation, window_number, *, period=None, alternative=True):
    """Prepare only. Call repository.save separately after write approval.

    COMPLETE applies to the retrieved window/period only, never the whole stay.
    Raw responses retain omissions and unnormalizable rows alongside projections.
    """
    captured = CaptureReader(reader)
    rows = captured.search(confirmation=confirmation)
    if len(rows) != 1:
        raise FolioError("A unique reservation is required.")
    row = rows[0]
    status = row.get("reservationStatus")
    if status is None and isinstance(row.get("roomStay"), dict):
        status = row["roomStay"].get("reservationStatus")
    # RSV getReservations represents checked-in reservations as InHouse.
    # Keep the source enum untouched in reservation_original; normalize only
    # the storage contract's status, never infer it from the search filter.
    if status == "InHouse":
        status = "CheckedIn"
    if status not in ("CheckedIn", "CheckedOut"):
        raise FolioError("Only source-confirmed CheckedIn or CheckedOut reservations can sync.")
    rid = internal_id(row)
    if row.get("hotelId") != reader.access.hotel_id:
        raise FolioError("Reservation hotel mismatch.")
    service = BillingService(captured)
    window = service.retrieve(rid, window_number, period=period, alternative=alternative)
    window.validate()
    if window.confidential or window.status is Integrity.UNAVAILABLE or not captured.pages:
        raise FolioError("No accessible snapshot was retrieved.")
    if any(t.hotel_id != reader.access.hotel_id or t.reservation_id != rid or
           t.window != window_number for t in window.transactions):
        raise FolioError("Transaction scope mismatch.")
    batch = wire({"version": 1, "hotel_id": reader.access.hotel_id, "reservation_id": rid,
                  "confirmation": confirmation, "reservation_status": status,
                  "reservation_original": row, "window_number": window_number,
                  "window": asdict(window), "pages": captured.pages,
                  "source": "OHIP", "normalizer": "guest_billing/v1"})
    # Retrieval time is provenance, not content identity.
    identity = {**batch, "pages": [{k: v for k, v in p.items() if k != "observed_at"}
                                    for p in batch["pages"]]}
    batch["idempotency_key"] = hashlib.sha256(json.dumps(
        identity, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    return batch
