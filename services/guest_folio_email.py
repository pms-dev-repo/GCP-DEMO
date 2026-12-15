"""Guest contact lookup and manual email preparation and guarded delivery."""
import hashlib
import re
import threading

_SEND_LOCK = threading.Lock()


def valid_email(value):
    if not isinstance(value, str) or len(value) > 254:
        return None
    value = value.strip()
    return value if re.fullmatch(r"[^\s<>@,;]+@[^\s<>@,;]+\.[^\s<>@,;]+", value) else None


def guest_contact(snapshot):
    raw = snapshot['batch'].get('reservation_original', {})
    guest = raw.get('reservationGuest', {})
    if not isinstance(guest, dict) or guest.get('guestRestricted') is True or guest.get('anonymization'):
        return None, None
    info = guest.get('profileInfo') or {}
    profile = info.get('profile') or guest.get('profile') or {}
    ids = info.get('profileIdList') or guest.get('profileIdList') or profile.get('profileIdList') or []
    if isinstance(ids, dict):
        ids = [ids]
    values = {str(i.get('id')) for i in ids if isinstance(i, dict)
              and str(i.get('type', '')).lower() == 'profile' and i.get('id')}
    if guest.get('type') == 'Profile' and guest.get('id'):
        values.add(str(guest['id']))
    profile_id = next(iter(values)) if len(values) == 1 else None
    return profile_id, profile_email(profile) or valid_email(guest.get('email'))


def recipient_contact(snapshot):
    """Use only this selected window's proven payee profile; never guest fallback."""
    from services.folio_payee import billing_recipient_profile
    _, routed, profile_id = billing_recipient_profile(snapshot['batch'])
    if routed:
        # Raw payee evidence supplies identity/name, not verified CRM contact data.
        return profile_id, None
    # The display helper deliberately falls back to a guest label on ambiguous
    # payee evidence. That display fallback is not permission to email a guest.
    guest_id, address = guest_contact(snapshot)
    batch = snapshot['batch']
    try:
        from services.guest_folios_ohip import internal_id
        for page in batch.get('pages', []):
            if not page.get('path', '').endswith('/folios'):
                continue
            payload = page.get('payload', {})
            if payload.get('warnings'):
                return None, None
            infos = payload.get('reservationFolioInformation', [])
            for info in infos if isinstance(infos, list) else [infos]:
                for window in info.get('folioWindows', []):
                    if window.get('folioWindowNo') != batch['window_number']:
                        continue
                    if (info.get('reservationInfo', {}).get('hotelId') != batch['hotel_id']
                            or internal_id(info.get('reservationInfo', {})) != batch['reservation_id']
                            or window.get('confidential', False) is not False):
                        return None, None
                    for source in [window, *window.get('folios', [])]:
                        if 'payeeInfo' not in source:
                            continue
                        payee = source['payeeInfo']
                        identity = payee.get('payeeId', {})
                        if (identity.get('type') != 'Profile' or not guest_id
                                or str(identity.get('id', '')) != guest_id
                                or not payee.get('payeeName')):
                            return None, None
    except (KeyError, TypeError, AttributeError, ValueError):
        return None, None
    return guest_id, address


def folio_subject(confirmation):
    return "Sandy Lane Folio \u2014 Confirmation " + str(confirmation)


def profile_email(profile):
    emails = profile.get('emails') or {}
    items = emails.get('emailInfo', []) if isinstance(emails, dict) else emails
    if isinstance(items, dict):
        items = [items]
    candidates = []
    for item in items:
        if not isinstance(item, dict):
            continue
        email = item.get('email') or item
        address = valid_email(email.get('emailAddress') or email.get('address'))
        if address:
            candidates.append((email.get('primaryInd') is True or item.get('primaryInd') is True, address))
    candidates.sort(key=lambda item: not item[0])
    return candidates[0][1] if candidates else None


def refresh_guest_email(reader, profile_id):
    if not isinstance(profile_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,200}', profile_id):
        raise ValueError('Recipient Profile ID unavailable.')
    payload = reader.get('/crm/v1/profiles/' + profile_id, {'fetchInstructions': ['Communication']})
    if 'profileDetails' in payload:
        infos = [{'profileIdList': payload.get('profileIdList', []), 'profile': payload['profileDetails']}]
    else:
        infos = payload.get('profileInfo', [])
    if isinstance(infos, dict):
        infos = [infos]
    if len(infos) != 1:
        raise ValueError('Recipient profile response mismatch.')
    info = infos[0]
    ids = info.get('profileIdList', [])
    if not any(str(i.get('id')) == profile_id and i.get('type') == 'Profile' for i in ids):
        raise ValueError('Recipient profile response mismatch.')
    return profile_email(info.get('profile') or {})


def prepare_email(recipient, subject, pdf, *, test_mode=True):
    # Fail closed: this function has no transport, provider, or delivery log.
    if test_mode is not True:
        raise ValueError('Real email delivery is disabled.')
    if not valid_email(recipient) or not subject.strip() or not isinstance(pdf, bytes) or not pdf.startswith(b'%PDF-'):
        raise ValueError('A valid guest email, subject and selected Preview PDF are required.')
    return {'message': 'Email prepared — test mode, not sent.',
            'attachment_sha256': hashlib.sha256(pdf).hexdigest(), 'sent': False}


ATTACHMENT_BODY = "Please find your Sandy Lane folio attached.\n\nKind regards,\nSandy Lane"


def delivery_available():
    """Inspect configuration only; never opens a network connection."""
    from services.front_desk_mail import mail_settings
    try:
        mail_settings()
        return True
    except (ValueError, TypeError):
        return False


def email_identity(context, recipient, subject, pdf, filename):
    prepare_email(recipient, subject, pdf)
    if '\r' in subject or '\n' in subject:
        raise ValueError('Subject must be a single line.')
    return hashlib.sha256(repr((context, recipient, subject, filename,
                               hashlib.sha256(pdf).hexdigest())).encode()).hexdigest()


def send_confirmed(state, identity, recipient, subject, pdf, filename, *, confirmed=False, transport=None):
    """Consume confirmation before I/O. Failure/uncertainty never retries itself."""
    with _SEND_LOCK:
        if not confirmed or state.get('confirmed') != identity or state.get('attempted'):
            return False
        prepare_email(recipient, subject, pdf)
        state['attempted'] = True
        state.pop('confirmed', None)
        state['status'] = 'Sending'
    try:
        if transport is None:
            if not delivery_available():
                raise ValueError('Email transport unavailable.')
            from services.front_desk_mail import send_email
            transport = send_email
        import uuid
        transport(recipient, subject, ATTACHMENT_BODY, str(uuid.uuid4()), pdf,
                  attachment_filename=filename)
        state['status'] = 'Accepted by mail server; inbox delivery is not verified.'
        return True
    except Exception as error:
        import logging
        from services.front_desk_mail import safe_mail_diagnostic
        diagnostic = safe_mail_diagnostic(error)
        state['diagnostic'] = diagnostic
        logging.getLogger(__name__).warning(
            "SMTP delivery outcome=%s category=%s stage=%s smtp_code=%s",
            diagnostic['outcome'], diagnostic['category'], diagnostic['stage'],
            diagnostic['smtp_code'])
        state['status'] = 'Delivery failed or uncertain. Check with the mail administrator before explicitly preparing another attempt.'
        state['status'] += (f" Diagnostic: {diagnostic['outcome']}; "
                            f"{diagnostic['category']}; stage={diagnostic['stage']}; "
                            f"SMTP={diagnostic['smtp_code'] or 'unavailable'}.")
        return False
