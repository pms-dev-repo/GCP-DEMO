"""SANDYL current occupancy/recent departures and immutable snapshots only."""
from datetime import date, datetime, timedelta
import re
from time import monotonic
from zoneinfo import ZoneInfo

import httpx
from postgrest import APIError

from services.guest_folios_ohip import FolioError, FolioSystemicError, internal_id, identifier
from services.guest_folio_sync import prepare_arrangement_reservation_windows
from services.ohip_client import OhipError
from services.ohip_diagnostics import CAPTURE_SUBCATEGORIES, ENDPOINTS, safe_metadata


DEFAULT_LOOKBACK_DAYS = 2
MAX_LOOKBACK_DAYS = 7


def validate_lookback(value):
    if type(value) is not int or not 0 <= value <= MAX_LOOKBACK_DAYS:
        raise ValueError("Departure lookback must be an integer from 0 to 7 days")
    return value


def departure_in_scope(row, today, lookback_days):
    try:
        departure = date.fromisoformat(str((row.get("roomStay") or {}).get("departureDate", ""))[:10])
    except ValueError:
        return False
    return today - timedelta(days=lookback_days) <= departure <= today


def barbados_today(now=None):
    now = now or datetime.now(ZoneInfo('America/Barbados'))
    if now.tzinfo is None:
        raise ValueError('Aware clock required')
    return now.astimezone(ZoneInfo('America/Barbados')).date()


def eligible(row, today, lookback_days=DEFAULT_LOOKBACK_DAYS):
    if row.get('hotelId') != 'SANDYL':
        raise FolioError('Property mismatch')
    stay = row.get('roomStay') or {}
    status = row.get('reservationStatus', stay.get('reservationStatus'))
    if status in ('Cancelled', 'NoShow'):
        return False
    if status not in ('InHouse', 'CheckedIn', 'CheckedOut'):
        raise FolioError('Unsupported current-day status')
    # InHouse is current occupancy even when its departure is in the future.
    return status in ('InHouse', 'CheckedIn') or departure_in_scope(row, today, lookback_days)


def discover(reader, route, today, lookback_days=DEFAULT_LOOKBACK_DAYS):
    """Bounded recent departures plus current occupancy, rediscovered every run."""
    validate_lookback(lookback_days)
    if route not in ("departures", "inhouse"):
        raise ValueError("Unknown discovery route")
    offset, total, seen, result = 0, None, set(), []
    for _ in range(1000):
        params = {'searchType': 'Any' if route == 'departures' else 'InHouse',
                  'recentlyAccessed': 'false', 'limit': 200, 'offset': offset}
        if route == 'departures':
            params.update(departureStartDate=(today - timedelta(days=lookback_days)).isoformat(),
                          departureEndDate=today.isoformat())
        payload = reader.get('/rsv/v1/hotels/SANDYL/reservations', params)
        if (not isinstance(payload, dict) or not isinstance(payload.get('reservations'), dict)
                or not {'reservationInfo', 'totalResults', 'hasMore'} <= payload['reservations'].keys()):
            raise FolioError('Discovery envelope incomplete')
        envelope = payload['reservations']
        rows = envelope['reservationInfo']
        count, more = envelope['totalResults'], envelope['hasMore']
        if (payload.get('warnings') or envelope.get('warnings') or not isinstance(rows, list)
                or len(rows) > 200 or type(count) is not int or count < 0 or type(more) is not bool
                or total is not None and total != count):
            raise FolioError('Discovery metadata incomplete')
        total = count
        for row in rows:
            rid = internal_id(row)
            if rid in seen:
                raise FolioError('Discovery repeated identity')
            seen.add(rid)
            if not eligible(row, today, lookback_days):
                continue
            stay = row.get('roomStay') or {}
            status = row.get('reservationStatus', stay.get('reservationStatus'))
            if route == 'departures' and not departure_in_scope(row, today, lookback_days):
                raise FolioError('Departure scope mismatch')
            if route == 'inhouse' and status not in ('InHouse', 'CheckedIn'):
                raise FolioError('Occupancy scope mismatch')
            result.append(row)
        if not more:
            if len(seen) != total:
                raise FolioError('Discovery terminal count mismatch')
            return result
        next_offset = envelope.get('offset')
        if not rows or type(next_offset) is not int or next_offset <= offset or len(seen) >= total:
            raise FolioError('Discovery continuation incomplete')
        offset = next_offset
    raise FolioSystemicError('Discovery page budget exhausted', category='budget_exhausted', endpoint='reservations')


class CurrentDayFatal(RuntimeError):
    """Sanitized partial outcome for an aborted run."""
    def __init__(self, summary):
        self.summary = summary
        super().__init__('Current-day run aborted')


_PERSISTENCE_EXCEPTION_TYPES = (
    APIError, FolioError, KeyError, TypeError, ValueError, RuntimeError,
    TimeoutError, ConnectionError, httpx.HTTPStatusError,
    httpx.TimeoutException, httpx.ConnectTimeout, httpx.ReadTimeout,
    httpx.WriteTimeout, httpx.PoolTimeout, httpx.TransportError,
    httpx.NetworkError, httpx.ConnectError, httpx.ReadError, httpx.WriteError,
    httpx.CloseError, httpx.LocalProtocolError, httpx.RemoteProtocolError,
    httpx.ProxyError, httpx.UnsupportedProtocol,
)


def _persistence_metadata(phase, exc):
    # Only typed metadata crosses the summary boundary. Never format the exception.
    status = None
    code = None
    if isinstance(exc, APIError):
        status = getattr(exc, 'http_status', None)
        code = exc.code
    elif isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
    status = status if type(status) is int and 100 <= status <= 599 else None

    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        category = 'timeout'
    elif isinstance(exc, (httpx.TransportError, ConnectionError)):
        category = 'connectivity'
    elif isinstance(exc, (APIError, httpx.HTTPStatusError)):
        category = 'http_error'
    else:
        category = 'unexpected'

    detail = dict(stage='persistence', phase=phase,
                  endpoint='plan' if phase == 'plan' else 'gf_save_indexed_batch',
                  category=category, http_status=status,
                  exception_type=type(exc).__name__ if type(exc) in _PERSISTENCE_EXCEPTION_TYPES else 'Exception')
    if type(code) is str and re.fullmatch(r'PGRST[0-9]{3}', code):
        detail['postgrest_code'] = code
    elif type(code) is str and re.fullmatch(r'(?:[0-9][A-Z0-9]|F0|HV|P0|XX)[A-Z0-9]{3}', code):
        # PostgREST uses the same code field for database SQLSTATEs.
        detail['sqlstate'] = code
    return detail


class ScopedReader:
    """Revalidate current source identity/scope before certified preparation."""
    def __init__(self, reader, rid, today, lookback_days=DEFAULT_LOOKBACK_DAYS):
        self.reader, self.rid, self.today = reader, rid, today
        self.lookback_days = validate_lookback(lookback_days)

    def __getattr__(self, name):
        return getattr(self.reader, name)

    def search(self, **kwargs):
        rows = self.reader.search(**kwargs)
        if len(rows) != 1 or internal_id(rows[0]) != self.rid or not eligible(rows[0], self.today, self.lookback_days):
            raise FolioError('Capture scope changed', subcategory='capture_scope_changed',
                             capture_endpoint='reservations')
        return rows


def run(reader, repository, *, now=None, lookback_days=DEFAULT_LOOKBACK_DAYS,
        prepare=prepare_arrangement_reservation_windows):
    validate_lookback(lookback_days)
    started = monotonic()
    today = barbados_today(now)
    summary = dict(date_barbados=today.isoformat(), lookback_days=lookback_days,
                   departure_start=(today - timedelta(days=lookback_days)).isoformat(), departures=0, inhouse=0, deduped=0,
                   reservations=0, windows=0, snapshots_created=0, unchanged=0, errors=0,
                   error_counts={}, discovered=0, attempted=0, succeeded=0, failed=0,
                   pending=0, failures=[], status="complete", fatal_category=None,
                   reservations_unchanged=0)

    def failed(stage):
        summary['errors'] += 1
        counts = summary['error_counts']
        counts[stage] = counts.get(stage, 0) + 1

    def finish():
        summary['pending'] = summary['deduped'] - summary['succeeded'] - summary['failed']
        summary['timing_seconds'] = round(monotonic() - started, 3)
        return summary

    def abort(category, *, stage=None, exc=None, subcategory=None, phase=None):
        if phase is None:
            detail = safe_metadata(exc)
            if subcategory is not None:
                detail["category"] = subcategory
            detail["stage"] = "auth" if detail["endpoint"] == "oauth_token" else stage
        else:
            detail = _persistence_metadata(phase, exc)
        summary["fatal_detail"] = detail
        failed(category)
        summary.update(status='fatal', fatal_category=category)
        raise CurrentDayFatal(finish()) from None

    union = {}
    for route in ('departures', 'inhouse'):
        try:
            rows = discover(reader, route, today, lookback_days)
            summary[route] = len(rows)
            summary['discovered'] += len(rows)
            for row in rows:
                union[internal_id(row)] = row
            summary['deduped'] = len(union)
        except (FolioSystemicError, OhipError) as exc:
            abort('ohip_global:' + safe_metadata(exc)['category'], stage='discovery_' + route, exc=exc)
        except FolioError:
            abort('discovery_' + route, stage='discovery_' + route, subcategory='discovery_incomplete')
        except Exception:
            abort('discovery_' + route, stage='discovery_' + route, subcategory='unexpected')
    for rid, row in union.items():
        if monotonic() - started > 23 * 60:
            abort('time_budget', stage='capture', subcategory='budget_exhausted')
        summary['reservations'] += 1
        summary['attempted'] += 1
        confirmation = None
        try:
            confirmations = [v['id'] for v in row['reservationIdList'] if v.get('type') == 'Confirmation']
            if len(confirmations) != 1:
                raise FolioError('Unique confirmation required', subcategory='confirmation_invalid')
            confirmation = identifier(confirmations[0])
            batches = prepare(ScopedReader(reader, rid, today, lookback_days), confirmation)
            if not batches or len({b['window_number'] for b in batches}) != len(batches):
                raise FolioError('Window inventory incomplete', subcategory='invalid_window_inventory')
            for batch in batches:
                if (batch['hotel_id'] != 'SANDYL' or batch['reservation_id'] != rid
                        or batch['confirmation'] != confirmation
                        or not batch['window'].get('terminal')
                        or 'pagination' in batch['window'].get('issues', ())
                        or 'count' in batch['window'].get('issues', ())):
                    raise FolioError('Window capture incomplete', subcategory='window_capture_incomplete')
            summary['windows'] += len(batches)
        except (FolioSystemicError, OhipError) as exc:
            abort('ohip_global:' + safe_metadata(exc)['category'], stage='capture', exc=exc)
        except FolioError as exc:
            from services.folio_arrangements import GAP
            if str(exc) == GAP:
                abort('arrangement_configuration', stage='capture', subcategory='configuration')
            failed('capture')
            summary['failed'] += 1
            subcategory = getattr(exc, 'subcategory', None)
            endpoint = getattr(exc, 'capture_endpoint', None)
            summary['failures'].append(dict(
                reservation_id=rid, confirmation=confirmation,
                category='reservation_capture_invalid', stage='capture',
                subcategory=subcategory if isinstance(subcategory, str) and subcategory in CAPTURE_SUBCATEGORIES else 'unknown',
                endpoint=endpoint if isinstance(endpoint, str) and endpoint in ENDPOINTS else 'unknown',
            ))
            continue
        except Exception:
            abort('unexpected_capture', stage='capture', subcategory='unexpected')
        created_before = summary['snapshots_created']
        for batch in batches:
            try:
                existing = repository.plan(batch)['snapshot'] == 'existing'
            except Exception as exc:
                abort('persistence_outcome_uncertain', phase='plan', exc=exc)
            if existing:
                summary['unchanged'] += 1
                continue
            try:
                repository.save(batch)
            except Exception as exc:
                abort('persistence_outcome_uncertain', phase='save', exc=exc)
            summary['snapshots_created'] += 1
        summary['succeeded'] += 1
        if summary['snapshots_created'] == created_before:
            summary['reservations_unchanged'] += 1
    if summary['failed']:
        summary['status'] = 'completed_with_failures'
    return finish()
