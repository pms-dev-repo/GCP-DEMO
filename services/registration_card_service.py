from datetime import datetime
from secrets import token_urlsafe

from services.demo import record, store


PRIVACY_CONSENT = "I authorize the hotel to process the information provided for purposes related to my stay."
MARKETING_CONSENT = "I would like to receive hotel news and promotional communications."


class RegistrationCardError(Exception):
    """The demo registration card could not accept the response."""


def list_registration_cards():
    return list(reversed(list(store().get("registrations", {}).values())))


def create_or_get_registration_card(guest):
    cards = store().setdefault("registrations", {})
    guest_id = guest["id"]
    if guest_id not in cards:
        number = f"RC-DEMO-{guest['confirmation_number']}"
        token = token_urlsafe(18)
        cards[guest_id] = {
            "guest_id": guest_id, "guest": {**guest, **guest["stay"]},
            "confirmation_number": guest["confirmation_number"], "token": token,
            "registration_card_number": number, "status": "Generated",
            "public_url": f"?registration_token={token}",
            "generated_at": datetime.now().isoformat(timespec="seconds"),
        }
    return cards[guest_id]


def send_registration_card_email(guest, card):
    if not guest.get("email") or card["status"] == "Signed":
        return False
    card.update(status="Sent", sent_at=datetime.now().isoformat(timespec="seconds"))
    record("Registration invitation", guest["email"], card["registration_card_number"])
    return True


def mark_card_opened(token):
    card = next((card for card in list_registration_cards() if card["token"] == token), None)
    if card and card["status"] in {"Generated", "Sent"}:
        card["status"] = "Opened"
    return card


def save_guest_response(*, token, response, signature_png):
    card = mark_card_opened(token)
    if not card or card["status"] == "Signed":
        raise RegistrationCardError("This demo card is unavailable or already signed.")
    guest = card["guest"]
    if not response["privacy_consent"]:
        raise RegistrationCardError("Please confirm the privacy consent.")
    if response["typed_signature"].casefold() != guest["full_name"].casefold():
        raise RegistrationCardError("Enter the fictitious guest's full name.")
    if response["email"] and not response["email"].lower().endswith("@example.invalid"):
        raise RegistrationCardError("Use a fictitious @example.invalid email for the demo.")
    signed_at = datetime.now().isoformat(timespec="seconds")
    card.update(status="Signed", completed_at=signed_at,
                response={**response, "signed_at": signed_at}, signature_png=signature_png,
                final_document={"status": "Generated", "attachment_state": "Simulated"})
    record("Registration completed", guest["full_name"], card["registration_card_number"])
    return card
