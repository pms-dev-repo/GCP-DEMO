"""Versioned property configuration and pure Style 4 projection. No IO on render."""
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone, date
import hashlib
import json

from services.folio_identity import CONTRACT as IDENTITY_CONTRACT, snapshot_key
from services.guest_billing import exact_total
from services.guest_folios_ohip import FolioError

ENDPOINT = '/fof/config/v1/folioArrangementCodes'
CONTRACT = 'Oracle/fofcfg/26.3.0.0'
RULE = 'oracle-style-4/v1'
ORDERING_RULE = 'check-association/source-encounter/v1'
# Ordering and PDF layout certified; snapshot/configuration safeguards still apply.
STYLE4_RELEASE_READY = True
GAP = 'Arrangement Summary is not yet available for this folio. Please choose Detailed Folio (1).'


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def membership(payload, hotel):
    if not isinstance(payload, dict) or payload.get('warnings') or set(payload) - {'folioArrangementCodes', 'links', 'warnings'}:
        raise FolioError(GAP)
    records = payload.get('folioArrangementCodes')
    if not isinstance(records, list) or not records:
        raise FolioError(GAP)
    result, arrangements = {}, set()
    for a in records:
        if (not isinstance(a, dict) or a.get('hotelId') != hotel or not isinstance(a.get('code'), str)
                or not a['code'] or a['code'] in arrangements or a.get('managedBy') != 'PropertyManaged'
                or not isinstance(a.get('description'), dict)
                or not isinstance(a['description'].get('defaultText'), str) or not a['description']['defaultText'].strip()
                or not isinstance(a.get('transactionCodes'), list)):
            raise FolioError(GAP)
        arrangements.add(a['code'])
        for code in a['transactionCodes']:
            if not isinstance(code, str) or not code.isascii() or not code.isdigit() or code in result:
                raise FolioError(GAP)
            result[code] = a
    return result


def capture_configuration(reader):
    """One bounded read through the existing authenticated FolioReader/session."""
    hotel = reader.access.hotel_id
    payload = reader.get(ENDPOINT, {'hotelIds': hotel, 'includeTransactionCodes': 'true'})
    membership(payload, hotel)
    payload = deepcopy(payload)
    captured_at = datetime.now(timezone.utc).isoformat()
    version = {'schema': 1, 'hotel_id': hotel, 'endpoint': ENDPOINT, 'contract': CONTRACT,
               'rule': RULE, 'captured_at': captured_at, 'http_status': 200,
               'temporal_scope': 'current_configuration_at_capture', 'payload': payload}
    version['sha256'] = digest(version)
    return version


def validate_configuration(config, hotel):
    if not isinstance(config, dict):
        raise FolioError(GAP)
    content = {k: v for k, v in config.items() if k != 'sha256'}
    if (config.get('sha256') != digest(content) or config.get('schema') != 1
            or config.get('hotel_id') != hotel or config.get('endpoint') != ENDPOINT
            or config.get('contract') != CONTRACT or config.get('rule') != RULE
            or config.get('http_status') != 200
            or config.get('temporal_scope') != 'current_configuration_at_capture'):
        raise FolioError(GAP)
    try:
        stamp = datetime.fromisoformat(config['captured_at'])
        if config.get('capture_precision') == 'date':
            date.fromisoformat(config['captured_at'])
        elif stamp.tzinfo is None:
            raise ValueError()
    except (KeyError, TypeError, ValueError):
        raise FolioError(GAP) from None
    return membership(config.get('payload'), hotel)


def attach_configuration(batch, config):
    """New immutable batch identity; never mutate or replace a stored snapshot.

    Only worker capture of a new source batch is supported. No historical backfill.
    """
    validate_configuration(config, batch['hotel_id'])
    if not compatible_capture(batch, config):
        raise FolioError('Configuration must accompany a new source capture.')
    result = deepcopy(batch)
    if 'arrangement_config' in result:
        raise FolioError('Arrangement configuration is already attached.')
    result['arrangement_config'] = deepcopy(config)
    result['identity_contract'] = IDENTITY_CONTRACT
    result['idempotency_key'] = snapshot_key(result)
    return result


def _legacy_snapshot_key(result):
    identity = {k: v for k, v in result.items() if k != 'idempotency_key'}
    identity['pages'] = [{k: v for k, v in p.items() if k != 'observed_at'} for p in result['pages']]
    return digest(identity)


def _number(value):
    if not isinstance(value, str) or not value.isascii() or not value.isdigit():
        raise FolioError(GAP)
    return int(value)


def arrangement_statement(statement):
    """Date, arrangements, check-associated individuals, independent postings.

    Currency, folio and side-state partitions cannot be merged. NULL is unknown,
    never zero. Unmapped occurrences retain their individual identities.
    """
    config = statement.arrangement_config
    ref, window = statement.reservation.reference, statement.window
    mapping = validate_configuration(config, ref.hotel_id)
    if statement.check_numbers is None:
        raise FolioError(GAP)
    checks = dict(statement.check_numbers)
    if len(checks) != len(statement.check_numbers) or any(
            not isinstance(v, str) or not v.strip() for v in checks.values()):
        raise FolioError(GAP)
    ids = [t.transaction_id for t in window.transactions]
    if len(ids) != len(set(ids)) or set(checks) - set(ids):
        raise FolioError(GAP)
    anchors = {}

    def association_scope(t):
        currencies = tuple(sorted({m.currency for m in (t.debit, t.credit) if m is not None}))
        return t.hotel_id, t.reservation_id, t.window, t.business_date, t.folio_id, currencies

    buckets = {}
    for ordinal, t in enumerate(window.transactions):
        if (t.hotel_id, t.reservation_id, t.window) != (ref.hotel_id, ref.reservation_id, window.number):
            raise FolioError(GAP)
        try:
            if date.fromisoformat(t.business_date).isoformat() != t.business_date:
                raise ValueError()
        except (ValueError, TypeError):
            raise FolioError(GAP) from None
        _number(t.transaction_id)
        _number(t.code)
        for m in (t.debit, t.credit):
            if m is not None and not m.amount.is_finite():
                raise FolioError(GAP)
        a = mapping.get(t.code)
        if a and checks.get(t.transaction_id):
            anchor = (association_scope(t), checks[t.transaction_id])
            if anchor in anchors:
                raise FolioError(GAP)
            anchors[anchor] = ordinal
        # An explicit NULL in a side must not disappear into a known subtotal.
        states = tuple(sorted((k, v) for k, v in t.amount_states
                              if k in ('debitAmount', 'creditAmount', 'debit', 'credit') and v == 'null'))
        currencies = {m.currency for m in (t.debit, t.credit) if m is not None}
        sides = (('single', next(iter(currencies))) if len(currencies) == 1 else
                 ('mixed', t.debit.currency if t.debit else None, t.credit.currency if t.credit else None))
        key = (t.business_date, t.folio_id, a['code'] if a else ('individual', ordinal), sides, states)
        buckets.setdefault(key, []).append(t)
    rows = []
    for ts in buckets.values():
        first = min(ts, key=lambda t: (_number(t.transaction_id), _number(t.code)))
        a = mapping.get(first.code)
        row = replace(first, code=max((t.code for t in ts), key=_number),
                      description=a['description']['defaultText'] if a else first.description,
                      debit=exact_total(t.debit for t in ts), credit=exact_total(t.credit for t in ts),
                      reference=None, posted=None, signed_amount=None, tax=None,
                      source_ids=tuple(('transaction', t.transaction_id) for t in ts)) if a else first
        anchor = anchors.get((association_scope(first), checks.get(first.transaction_id))) if not a else None
        fallback = (_number(first.transaction_id), _number(row.code))
        order = (0, *fallback) if a else ((1, anchor, *fallback) if anchor is not None else (2, *fallback))
        rows.append((row.business_date, order, row))
    rows.sort(key=lambda item: item[:-1])
    window = deepcopy(window)
    window.transactions = [item[-1] for item in rows]
    fingerprint = digest([statement.fingerprint, RULE, ORDERING_RULE, config['sha256'], statement.check_numbers])
    return replace(statement, window=window, fingerprint=fingerprint, folio_style=4)


def arrangement_unavailable_reason(statement):
    """One generation decision for UI and dispatch; never supplies missing config."""
    if not STYLE4_RELEASE_READY:
        return 'Arrangement Summary is not enabled for release. Please choose Detailed Folio (1).'
    if statement.arrangement_config is None:
        return ('The selected saved snapshot has no compatible versioned arrangement configuration. '
                'Please choose Detailed Folio (1).')
    if statement.window.status.value == 'INCONSISTENT':
        return 'The selected window has inconsistent billing data. No guest folio can be released.'
    try:
        validate_configuration(statement.arrangement_config, statement.reservation.reference.hotel_id)
    except (FolioError, ValueError, TypeError, KeyError):
        return 'The selected snapshot arrangement configuration is invalid. Please choose Detailed Folio (1).'
    if statement.check_numbers is None:
        return 'The selected snapshot has invalid check association evidence. Please choose Detailed Folio (1).'
    try:
        arrangement_statement(statement)
    except (FolioError, ValueError, TypeError, KeyError):
        return 'The selected snapshot does not satisfy Type 4 projection requirements. Please choose Detailed Folio (1).'
    return None


def arrangement_available(statement):
    return arrangement_unavailable_reason(statement) is None


def compatible_capture(batch, config):
    """No retroactive attribution of current configuration to historical batches."""
    try:
        validate_configuration(config, batch['hotel_id'])
        captured = datetime.fromisoformat(config['captured_at'])
        if captured.tzinfo is None or config.get('capture_precision') == 'date':
            return False
        pages = batch['pages']
        ages = [(datetime.fromisoformat(p['observed_at']) - captured).total_seconds() for p in pages]
        return bool(ages) and all(0 <= age <= 3600 for age in ages)
    except (KeyError, TypeError, ValueError, FolioError):
        return False


def stored_configuration(batch):
    config = batch.get('arrangement_config')
    if not compatible_capture(batch, config):
        return None
    contract = batch.get('identity_contract')
    if contract not in (None, IDENTITY_CONTRACT):
        return None
    key = snapshot_key(batch) if contract == IDENTITY_CONTRACT else _legacy_snapshot_key(batch)
    if key != batch['idempotency_key']:
        return None
    return deepcopy(config)
