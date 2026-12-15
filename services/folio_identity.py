"""Canonical v2 persistence identity; explicit exclusions, never recursive stripping.

Unknown source fields and raw financial provenance remain identity-bearing.
The original capture envelope stays immutable in the first stored snapshot.
"""
from copy import deepcopy
import hashlib
import json

CONTRACT = 'guest-folio-content/v2'


def canonical_hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                     ensure_ascii=False, allow_nan=False).encode('utf-8')).hexdigest()


def configuration_content(config):
    result = deepcopy(config)
    # sha256 authenticates the complete capture envelope (legacy reader contract).
    # captured_at is observation time, not a configuration effective date.
    result.pop('sha256', None)
    result.pop('captured_at', None)
    payload = result['payload']
    payload.pop('links', None)  # transport navigation only, not arrangement membership
    records = payload['folioArrangementCodes']
    for record in records:
        record['transactionCodes'] = sorted(record['transactionCodes'])
    payload['folioArrangementCodes'] = sorted(records, key=lambda record: record['code'])
    return result


def configuration_fingerprint(config):
    return canonical_hash(configuration_content(config))


def snapshot_content(batch):
    result = deepcopy(batch)
    result.pop('idempotency_key', None)
    for page in result['pages']:
        page.pop('observed_at', None)
    if 'arrangement_config' in result:
        result['arrangement_config'] = configuration_content(result['arrangement_config'])
    return result


def snapshot_key(batch):
    return canonical_hash(snapshot_content(batch))
