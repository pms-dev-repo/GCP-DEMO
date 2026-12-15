"""GF-02B.4: pure RSV 26.2 contract rehearsal. No live transport or CLI.

Sensitive objects must never be logged/serialized; only report() is public output.
No application, configuration, token, environment, filesystem or HTTP imports.
"""
from dataclasses import dataclass, field
from urllib.parse import urlencode


@dataclass(frozen=True)
class Search:
    confirmations: tuple[str, ...] = field(repr=False)
    offset: int = 0
    limit: int = 20

    def __post_init__(self):
        if (type(self.confirmations) is not tuple or not self.confirmations
                or len(self.confirmations) > 20
                or any(type(v) is not str or not v or len(v) > 100
                       or not v.isascii() or not v.isalnum() for v in self.confirmations)
                or len(set(self.confirmations)) != len(self.confirmations)
                or type(self.offset) is not int or self.offset < 0
                or type(self.limit) is not int or not 1 <= self.limit <= 20):
            raise ValueError('Invalid offline search')

    def query(self):
        """Sensitive wire data, never diagnostic output. Multi = repeated keys."""
        return urlencode([('confirmationNumberList', v) for v in self.confirmations]
                         + [('offset', self.offset), ('limit', self.limit)])


@dataclass(frozen=True)
class ReservationIdentity:
    internal_id: str = field(repr=False)
    confirmation: str = field(repr=False)
    hotel: str = 'SANDYL'


@dataclass(frozen=True)
class Result:
    outcome: str
    status: int | None = None
    count: int = 0
    next_offset: int | None = None
    identities: tuple[ReservationIdentity, ...] = field(default=(), repr=False)

    def report(self):
        return {'mode': 'offline', 'contract': 'RSV 26.2.0.0',
                'compatibility_verified': False, 'outcome': self.outcome,
                'http_status': self.status, 'candidate_count': self.count,
                'next_offset': self.next_offset}


@dataclass(frozen=True)
class FixtureTransport:
    """In-memory HTTP response mock; no URLs, headers, credentials or callbacks."""
    status: int
    payload: object = field(default=None, repr=False)


def diagnose(search, *, transport=None, dry_run=True):
    """Dry run by default. Only exact in-memory fixture transport is accepted.

    One page only. Continuation is reported, never followed automatically.
    Missing hasMore is deliberately stricter than Oracle's documented default.
    """
    if type(search) is not Search:
        return Result('invalid_search')
    if dry_run is not False:
        return Result('dry_run')
    if type(transport) is not FixtureTransport:
        return Result('transport_blocked')
    status = transport.status
    if type(status) is not int or not 100 <= status <= 599:
        return Result('unknown_status')
    if status != 200:
        outcome = {204: 'no_content', 401: 'unauthorized', 403: 'forbidden',
                   429: 'rate_limited'}.get(status, 'server_error' if status >= 500 else 'http_error')
        return Result(outcome, status)
    body = transport.payload
    if type(body) is not dict or body.get('warnings') or body.get('links'):
        return Result('unknown_response', status)
    page = body.get('reservations')
    if type(page) is not dict or type(page.get('reservationInfo')) is not list:
        return Result('unknown_response', status)
    rows = page['reservationInfo']
    if (type(page.get('hasMore')) is not bool
            or type(page.get('offset')) is not int or page['offset'] != search.offset
            or type(page.get('limit')) is not int or page['limit'] != search.limit
            or len(rows) > search.limit):
        return Result('unknown_pagination', status)
    for key in ('count', 'totalResults', 'totalPages'):
        if key in page and (type(page[key]) is not int or page[key] < 0):
            return Result('unknown_pagination', status)
    if ('count' in page and page['count'] != len(rows)
            or 'totalResults' in page and (page['totalResults'] < search.offset + len(rows)
                or not page['hasMore'] and page['totalResults'] != search.offset + len(rows))):
        return Result('unknown_pagination', status)
    identities = []
    for row in rows:
        if type(row) is not dict:
            return Result('unknown_response', status)
        if row.get('hotelId') != 'SANDYL':
            return Result('hotel_unverified', status)
        ids = row.get('reservationIdList')
        if type(ids) is not list or any(type(i) is not dict for i in ids):
            return Result('identity_unverified', status)
        internal = [i.get('id') for i in ids if i.get('type') == 'Reservation']
        confirmation = [i.get('id') for i in ids if i.get('type') == 'Confirmation']
        if (len(internal) != 1 or len(confirmation) != 1
                or type(internal[0]) is not str or not internal[0].isascii()
                or not internal[0].isdigit() or len(internal[0]) > 100
                or type(confirmation[0]) is not str
                or confirmation[0] not in search.confirmations):
            return Result('identity_unverified', status)
        identities.append(ReservationIdentity(internal[0], confirmation[0]))
    if (len({i.internal_id for i in identities}) != len(identities)
            or len({i.confirmation for i in identities}) != len(identities)):
        return Result('ambiguous', status, len(rows))
    if page['hasMore']:
        if not rows:
            return Result('unknown_pagination', status)
        return Result('continuation_required', status, len(rows), search.offset + search.limit)
    if search.offset:
        return Result('partial_scope', status, len(rows))
    if not rows:
        return Result('no_match', status)
    if set(i.confirmation for i in identities) != set(search.confirmations):
        return Result('partial_match', status, len(rows))
    return Result('resolved_offline', status, len(rows), identities=tuple(identities))
