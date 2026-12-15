"""Persistent manual delivery. No automatic retries or scheduler."""
from datetime import datetime, timezone, timedelta
import hashlib


def delivery_status(attempts):
    if attempts is None:
        return 'Status unavailable'
    events = [e for a in attempts for e in a.get('gf_delivery_events', [])]
    if any(e['event'] == 'sent' for e in events):
        return 'Sent'
    if not attempts:
        return 'Not Sent'
    latest = max(attempts, key=lambda a: a['created_at'])
    kinds = {e['event'] for e in latest.get('gf_delivery_events', [])}
    if 'uncertain' in kinds:
        return 'Uncertain'
    if 'failed' in kinds:
        return 'Failed'
    age = datetime.now(timezone.utc) - datetime.fromisoformat(latest['created_at'].replace('Z', '+00:00'))
    return 'Uncertain' if age > timedelta(minutes=5) else 'Sending'


class DeliveryRepository:
    def __init__(self, client, reauthorize, expected_access):
        self.client, self.reauthorize, self.access = client, reauthorize, expected_access

    def check(self):
        current = self.reauthorize()
        if current != self.access or not current.permits(self.access.hotel_id):
            raise ValueError('Delivery access changed')
        return current

    def history(self, **filters):
        self.check()
        q = self.client.table('gf_delivery_attempts').select('*,gf_delivery_events(*)').eq('hotel_id', self.access.hotel_id)
        allowed = {'reservation_id', 'snapshot_key', 'window_number', 'folio_type', 'attachment_sha256', 'renderer_context'}
        if set(filters) - allowed:
            raise ValueError('Invalid delivery filter')
        for k, v in filters.items():
            q = q.eq(k, v)
        rows = q.order('created_at', desc=True).limit(200).execute().data
        if not isinstance(rows, list) or len(rows) >= 200:
            raise ValueError('Delivery status unavailable')
        return rows

    def browse(self, page=1, confirmation='', recipient=''):
        self.check()
        if type(page) is not int or page < 1:
            raise ValueError('Invalid history page')
        q = self.client.table('gf_delivery_attempts').select('*,gf_delivery_events(*)').eq('hotel_id', self.access.hotel_id)
        for key, value in (('confirmation', confirmation), ('recipient', recipient)):
            if value:
                q = q.eq(key, value.strip())
        rows = q.order('created_at', desc=True).order('id').range((page-1)*100, page*100-1).execute().data
        if not isinstance(rows, list):
            raise ValueError('Delivery history unavailable')
        return rows

    def claim(self, payload):
        access = self.check()
        if payload['hotel_id'] != access.hotel_id or payload['actor'] != access.subject_id:
            raise ValueError('Delivery context mismatch')
        return self.client.rpc('gf_claim_delivery', {'p': payload}).execute().data is True

    def record(self, attempt, event, result=None):
        self.check()
        self.client.rpc('gf_record_delivery', {'p_id': attempt, 'p_event': event, 'p_result': result,
            'p_hotel': self.access.hotel_id, 'p_actor': self.access.subject_id}).execute()


def send_tracked(repo, payload, recipient, subject, pdf, filename, *, transport=None, progress=lambda stage: None):
    from services.guest_folio_email import prepare_email, ATTACHMENT_BODY
    from services.front_desk_mail import safe_mail_diagnostic
    progress('PDF validation/preparation')
    prepare_email(recipient, subject, pdf)
    if '\r' in subject or '\n' in subject:
        raise ValueError('Subject must be a single line')
    if payload['recipient'] != recipient or payload['attachment_sha256'] != hashlib.sha256(pdf).hexdigest():
        raise ValueError('Attachment/recipient context mismatch')
    progress('Recording attempt')
    # Ambiguous claim response is never retried and cannot reach SMTP.
    if not repo.claim(payload):
        return 'Existing claim: no email submitted'
    try:
        repo.record(payload['id'], 'submission_started')
    except Exception:
        return 'Uncertain: tracking unavailable; no email submitted; claim blocked'
    try:
        if transport is None:
            from services.front_desk_mail import send_email
            transport = send_email
        transport(recipient, subject, ATTACHMENT_BODY, payload['id'], pdf,
                  attachment_filename=filename, progress=progress)
    except Exception as error:
        diagnostic = safe_mail_diagnostic(error)
        event = 'failed' if diagnostic['outcome'] == 'FAILED' else 'uncertain'
        progress('Recording result')
        try:
            repo.record(payload['id'], event, 'transport_failure' if event == 'failed' else 'unknown')
        except Exception:
            return 'Uncertain: audit unavailable; claim blocked; do not repeat'
        return 'Failed' if event == 'failed' else 'Uncertain: do not repeat without administrator review'
    progress('Recording result')
    try:
        repo.record(payload['id'], 'sent', 'accepted')
    except Exception:
        return 'Uncertain: SMTP accepted; audit incomplete; claim blocked; do not repeat'
    return 'Sent: SMTP accepted; inbox delivery is not verified'
