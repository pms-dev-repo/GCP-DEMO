"""Selected-window billing recipient from immutable Oracle payee evidence only.

No routing-rule interpretation, profile lookup, sibling fallback, or I/O.
Oracle CSH folioWindowType.payeeInfo is the window's configured payee.
"""
from services.guest_folios_ohip import FolioError, internal_id


def _text(value):
    return (value.strip() if isinstance(value, str) and value.strip()
            and not any(ord(c) < 32 for c in value) else None)


def guest_name(batch):
    guest = batch.get('reservation_original', {}).get('reservationGuest', {})
    if not isinstance(guest, dict) or guest.get('guestRestricted') is not False or guest.get('anonymization'):
        return None
    return ' '.join(v for v in (_text(guest.get('givenName')), _text(guest.get('surname'))) if v) or None


def billing_recipient_profile(batch):
    """Return (display name, external payee, profile ID) for the selected window.

    Require one consistent Profile ID/name for this exact hotel/reservation/window.
    A configured window payee may be corroborated by folio payees. Legacy folio
    payees alone must cover every folio in each observed selected window. Missing,
    malformed, restricted or conflicting evidence never selects an external name.
    """
    fallback = (guest_name(batch), False, None)
    guest = batch.get('reservation_original', {}).get('reservationGuest', {})
    owner = _text(guest.get('id')) if isinstance(guest, dict) else None
    if not owner or fallback[0] is None:
        return fallback
    recipients = set()

    def observe(payee):
        if not isinstance(payee, dict):
            raise ValueError
        identity = payee.get('payeeId', {})
        if not isinstance(identity, dict) or identity.get('type') != 'Profile':
            raise ValueError
        pid, name = _text(identity.get('id')), _text(payee.get('payeeName'))
        if not pid or not name:
            raise ValueError
        recipients.add((pid, name))

    try:
        for page in batch.get('pages', []):
            # The transactions endpoint does not carry configured window payees.
            if not page.get('path', '').endswith('/folios'):
                continue
            payload = page.get('payload', {})
            if payload.get('warnings'):
                return fallback
            infos = payload.get('reservationFolioInformation', [])
            for info in infos if isinstance(infos, list) else [infos]:
                for window in info.get('folioWindows', []):
                    if window.get('folioWindowNo') != batch['window_number']:
                        continue
                    identity = info.get('reservationInfo', {})
                    if (identity.get('hotelId') != batch['hotel_id']
                            or internal_id(identity) != batch['reservation_id']
                            or window.get('confidential', False) is not False):
                        return fallback
                    configured = 'payeeInfo' in window
                    if configured:
                        observe(window['payeeInfo'])
                    folios = window.get('folios', [])
                    for folio in folios:
                        if 'payeeInfo' in folio:
                            observe(folio['payeeInfo'])
                        elif not configured:
                            return fallback
        if len(recipients) == 1:
            pid, name = next(iter(recipients))
            if pid != owner:
                return name, True, pid
    except (KeyError, TypeError, AttributeError, ValueError, FolioError):
        pass
    return fallback


def billing_recipient(batch):
    name, routed, _ = billing_recipient_profile(batch)
    return name, routed
