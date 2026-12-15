from math import ceil

from services.demo import record, reservations


class SmsLoadError(Exception):
    pass


def load_sms_departures(code, day):
    return [{**guest, "eligible": guest["room"] != "203", "phone_masked": "••• 010" + guest["room"][-1],
             "ineligible_reason": "Demo opt-out"}
            for guest in reservations(code) if guest["stay"]["departure_date"] == day
            and guest["reservation_status"] != "Cancelled"]


def sms_guest_name(guest):
    return guest["full_name"]


def personalize_message(template, guest, hotel_name):
    fields = {**guest["stay"], "salutation": guest["full_name"], "guest_name": guest["full_name"],
              "guest_title": "", "first_name": guest["first_name"], "hotel_name": hotel_name}
    for field, value in fields.items():
        template = template.replace("{{" + field + "}}", str(value))
    return template


def sms_segment_info(message):
    if not message:
        return 0, "GSM-7"
    extended = "^{}\\[~]|€"
    basic = (
        "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./"
        "0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿"
        "abcdefghijklmnopqrstuvwxyzäöñüà"
    )
    if all(character in basic or character in extended for character in message):
        length = sum(2 if character in extended else 1 for character in message)
        return (1 if length <= 160 else ceil(length / 153)), "GSM-7"
    length = len(message.encode("utf-16-le")) // 2
    return (1 if length <= 70 else ceil(length / 67)), "Unicode"


def send_recipient_message(*, client_code, guest, body, send_mode, sent_by, batch_id):
    if not guest.get("eligible") or not body.strip():
        raise ValueError("The demo message requires an eligible guest and message content.")
    record(f"SMS ({send_mode})", guest["full_name"], body, client_code)
