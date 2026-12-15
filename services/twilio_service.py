from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import streamlit as st
from twilio.base.exceptions import TwilioRestException
from twilio.rest import Client
from services.settings import get_setting


class TwilioConfigurationError(RuntimeError):
    """Raised when the Twilio integration is not configured."""


class InvalidPhoneNumberError(ValueError):
    """Raised when a destination phone number cannot be normalized."""


@dataclass(frozen=True)
class SMSResult:
    sid: str
    status: str
    to: str
    from_number: str


def _secret(name: str) -> str:
    value = str(get_setting(name) or "").strip()
    if not value:
        raise TwilioConfigurationError(f"{name} cannot be empty.")
    return value


@st.cache_resource(show_spinner=False)
def get_twilio_client() -> Client:
    return Client(_secret("TWILIO_ACCOUNT_SID"), _secret("TWILIO_AUTH_TOKEN"))


def normalize_phone_number(value: Any, default_country_code: str | None = None) -> str:
    """Normalize a destination to E.164 without guessing a country silently."""
    raw = str(value or "").strip()
    if not raw:
        raise InvalidPhoneNumberError("Missing phone number.")

    cleaned = re.sub(r"[^\d+]", "", raw)
    if cleaned.startswith("00"):
        cleaned = "+" + cleaned[2:]
    elif cleaned.startswith("011"):
        cleaned = "+" + cleaned[3:]

    digits = re.sub(r"\D", "", cleaned)
    if not cleaned.startswith("+"):
        if not default_country_code:
            raise InvalidPhoneNumberError("An international country code is required.")
        country_digits = re.sub(r"\D", "", default_country_code)
        if digits.startswith("0"):
            digits = digits[1:]
        if not digits.startswith(country_digits):
            digits = country_digits + digits

    if not 8 <= len(digits) <= 15 or digits.startswith("0"):
        raise InvalidPhoneNumberError("The phone number is not valid E.164.")
    return f"+{digits}"


def mask_phone_number(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) < 5:
        return "••••"
    return f"+{digits[:2]}{'•' * max(len(digits) - 6, 3)}{digits[-4:]}"


def sms_segment_info(body: str) -> tuple[int, str]:
    gsm_basic = (
        "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞ"
        " !\"#¤%&'()*+,-./0123456789:;<=>?"
        "¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
        "¿abcdefghijklmnopqrstuvwxyzäöñüà"
    )
    gsm_extended = "^{}\\[~]|€"
    text = str(body or "")
    is_gsm = all(char in set(gsm_basic + gsm_extended) for char in text)
    if is_gsm:
        units = sum(2 if char in gsm_extended else 1 for char in text)
        return (1 if units <= 160 else (units + 152) // 153), "GSM-7"
    return (1 if len(text) <= 70 else (len(text) + 66) // 67), "UCS-2"


def send_sms(*, to: str, body: str, client: Any | None = None) -> SMSResult:
    destination = normalize_phone_number(to)
    sender = normalize_phone_number(_secret("TWILIO_PHONE_NUMBER"))
    message_body = str(body or "").strip()
    if not message_body:
        raise ValueError("SMS message cannot be empty.")
    if len(message_body) > 1600:
        raise ValueError("SMS message is too long.")

    twilio_client = client or get_twilio_client()
    try:
        message = twilio_client.messages.create(
            body=message_body,
            from_=sender,
            to=destination,
        )
    except TwilioRestException as exc:
        code = f" (Twilio {exc.code})" if exc.code else ""
        raise RuntimeError(f"Twilio rejected the message{code}.") from exc

    return SMSResult(
        sid=str(message.sid),
        status=str(message.status or "queued"),
        to=destination,
        from_number=sender,
    )
