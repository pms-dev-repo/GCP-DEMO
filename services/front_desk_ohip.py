"""OHIP contracts: Oracle hospitality-api-docs property v1 (26.2).

Only explicit staff synchronization writes to OPERA. No payment operations.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
from uuid import uuid4

import requests
from services.ohip_client import OhipClient, OhipError
from services.ohip_config import load_ohip_config


class FrontDeskOhip:
    def __init__(self, config: dict):
        self.settings = config.get("front_desk", {})
        self.client = OhipClient(load_ohip_config(config))
        self.hotel = self.client.config.hotel_id

    def request(self, method: str, path: str, **kwargs) -> dict:
        request_id = str(uuid4())
        try:
            response = self.client.session.request(method, self.client.config.gateway_url + path,
                headers={**self.client._reservation_headers(self.client.get_access_token(), request_id), "Content-Type": "application/json"},
                timeout=self.client.timeout, **kwargs)
        except requests.RequestException:
            raise OhipError(f"OHIP result could not be confirmed. Request {request_id}.") from None
        if response.status_code not in (200, 201, 204):
            raise OhipError(f"OHIP returned HTTP {response.status_code}. Request {request_id}.")
        if response.status_code == 204 or not response.content:
            return {}
        try:
            result = response.json()
        except ValueError:
            raise OhipError(f"OHIP returned an invalid response. Request {request_id}.") from None
        if result.get("warnings"):
            raise OhipError(f"OHIP returned warnings; staff must verify the result. Request {request_id}.")
        return result

    def folio(self, reservation_id: str) -> dict:
        path = f"/csh/v1/hotels/{quote(self.hotel, safe='')}/reservations/{quote(reservation_id, safe='')}/folios"
        payload = self.request("GET", path, params={"guestPayOnly": "true", "summaryOnly": "false", "fetchInstructions": ["Postings", "Windowbalances", "Guestpay"], "limit": 4000})
        return normalize_folio(payload)

    def attach_registration(self, reservation_id: str, request_id: str, pdf: bytes) -> None:
        link_type = str(self.settings.get("attachment_link_type", "")).strip()
        if not self.settings.get("opera_write_enabled") or not link_type:
            raise ValueError("OPERA synchronization needs the hotel's validated attachment link type and write configuration.")
        self.request("POST", "/medcfg/v1/fileAttachments", json={
            "linkId": reservation_id, "linkType": link_type, "hotelId": self.hotel,
            "fileName": f"GCP-Registration-{request_id}.pdf", "description": "Signed GCP pre-registration card",
            "globalYN": "N", "overwriteExistingFileYN": "Y", "fileAttachment": base64.b64encode(pdf).decode("ascii")})

    def preregister(self, reservation_id: str, confirmation: str) -> None:
        if not self.settings.get("opera_write_enabled"):
            raise ValueError("OPERA synchronization is not enabled.")
        self.request("POST", f"/rsv/v1/hotels/{quote(self.hotel, safe='')}/reservations/{quote(reservation_id, safe='')}/preCheckIn", json={
            "reservation": {"hotelId": self.hotel, "reservationId": {"id": confirmation, "type": "Confirmation", "idContext": "OPERA"}}})


def normalize_folio(payload: dict) -> dict:
    windows = payload.get("reservationFolioInformation", {}).get("folioWindows", [])
    if not windows:
        raise ValueError("No guest-pay folio was returned by OPERA.")
    rows, balances, currencies = [], [], set()
    for window in windows:
        if window.get("confidential"):
            continue
        if window.get("hasMore") or window.get("billingSummary"):
            raise ValueError("The folio is incomplete or summarized. It cannot be sent for approval.")
        balance = window.get("balance", {})
        currency = balance.get("currencyCode")
        try:
            amount = Decimal(str(balance["amount"]))
            if not amount.is_finite() or not currency:
                raise ValueError
        except (KeyError, ValueError, InvalidOperation):
            raise ValueError("OPERA did not provide a valid folio balance and currency.") from None
        currencies.add(currency)
        balances.append(amount)
        window_rows = 0
        for folio in window.get("folios", []):
            for posting in folio.get("postings", []):
                if not any(key in posting for key in ("debitAmount", "creditAmount")):
                    raise ValueError("A folio posting is missing its debit and credit amounts.")
                for key in ("debitAmount", "creditAmount"):
                    money = posting.get(key, {})
                    try:
                        if money.get("currencyCode", currency) != currency or not Decimal(str(money.get("amount", 0))).is_finite():
                            raise ValueError
                    except (ValueError, InvalidOperation):
                        raise ValueError("A folio posting has an invalid amount or currency.") from None
                window_rows += 1
                rows.append({"Window": window.get("folioWindowNo"), "Date": posting.get("transactionDate"),
                    "Description": posting.get("transactionDescription", ""),
                    "Debit": str(posting.get("debitAmount", {}).get("amount", 0)),
                    "Credit": str(posting.get("creditAmount", {}).get("amount", 0))})
        if amount != 0 and not window_rows:
            raise ValueError("OPERA returned a balance without its detailed postings.")
    if len(currencies) != 1:
        raise ValueError("A single guest-pay currency is required.")
    return {"rows": rows, "balance": str(sum(balances, Decimal(0))), "currency": currencies.pop(), "as_of": datetime.now(timezone.utc).isoformat()}
