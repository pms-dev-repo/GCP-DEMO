"""Read-only, session-local Sandy Lane folios. Oracle RSV/CSH 26.3.0.0.

Never substitute the reporting database, persist payloads, infer currencies or
derive debits/credits from transaction signs. Missing values remain missing.
"""
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
import uuid

import requests

from services.guest_folios_models import AccessContext, CURRENCY_CODES
from services.ohip_client import OhipClient, OhipError
from services.folio_http import validate_request

GATEWAY = "https://mtcu11pr.hospitality-api.us-ashburn-1.ocs.oraclecloud.com"
FETCH = ("Reservation", "Windowbalances", "Postings")


class FolioError(RuntimeError):
    """Fixed local diagnostic only; never include remote messages or identifiers."""

    def __init__(self, *args, subcategory=None, capture_endpoint=None):
        super().__init__(*args)
        self.subcategory = subcategory
        self.capture_endpoint = capture_endpoint


from services.ohip_diagnostics import SafeOhipMetadata, endpoint_name, http_category


class FolioSystemicError(SafeOhipMetadata, FolioError):
    """Global access/configuration/transport failure."""


def validate_target(config, access):
    if not isinstance(access, AccessContext) or not access.permits(config.hotel_id):
        raise FolioSystemicError("Access denied for the selected hotel.", category="authorization")
    if (config.gateway_url, config.enterprise_id, config.hotel_id) != (GATEWAY, "ESANDY", "SANDYL"):
        raise FolioSystemicError("Sandy Lane configuration mismatch.", category="configuration")


def identifier(value):
    if not isinstance(value, str) or not value or len(value) > 2000 or any(ord(c) < 32 for c in value) or value in (".", ".."):
        raise FolioError("Invalid reservation identifier.")
    return value


def internal_id(row):
    values = row.get("reservationIdList")
    if not isinstance(values, list):
        raise FolioError("Missing internal reservation identity.")
    ids = [v.get("id") for v in values if isinstance(v, dict) and v.get("type") == "Reservation"]
    if len(ids) != 1:
        raise FolioError("Ambiguous internal reservation identity.")
    return identifier(ids[0])


def money(value):
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("currencyCode") not in CURRENCY_CODES:
        raise FolioError("Missing or unsupported currency in an amount.")
    amount = value.get("amount")
    if isinstance(amount, bool) or not isinstance(amount, (str, int, float, Decimal)):
        raise FolioError("Missing or invalid monetary amount.")
    try:
        number = Decimal(str(amount))
    except InvalidOperation:
        raise FolioError("Invalid monetary amount.") from None
    if not number.is_finite():
        raise FolioError("Non-finite monetary amount.")
    return number, value["currencyCode"]


@dataclass(repr=False)
class Window:
    number: int
    rows: list = field(default_factory=list)
    balance: tuple | None = None
    currency: str | None = None
    complete: bool = False
    blocked: bool = False
    next_offset: int | None = None
    confidential: bool = False


def currency_diagnostic(source):
    """Closed vocabulary only: no amounts, IDs, codes or remote text escape.

    Currency groups are local to this window, not currency conversion evidence.
    Missing currency is never inherited from balance, folio or another amount.
    """
    groups = {}
    fields = {key: set() for key in (
        "balance", "folioAmount", "postedAmount", "debitAmount", "creditAmount",
        "transactionAmount")}

    def observe(key, container):
        value = container.get(key)
        if value is None:
            fields[key].add("absent")
        elif key == "transactionAmount":
            fields[key].add("numeric_without_currency" if type(value) in (int, float, Decimal)
                            else "invalid_type")
        elif not isinstance(value, dict):
            fields[key].add("invalid_type")
        else:
            code = value.get("currencyCode")
            if code is None:
                fields[key].add("currency_absent_no_inheritance")
            elif not isinstance(code, str) or code not in CURRENCY_CODES:
                fields[key].add("currency_unsupported")
            else:
                if code not in groups:
                    groups[code] = "currency_group_" + str(len(groups) + 1)
                fields[key].add(groups[code])

    observe("balance", source)
    folios = source.get("folios")
    if isinstance(folios, list):
        for folio in folios:
            if not isinstance(folio, dict):
                continue
            observe("folioAmount", folio)
            postings = folio.get("postings")
            if isinstance(postings, list):
                for posting in postings:
                    if isinstance(posting, dict):
                        for key in ("postedAmount", "debitAmount", "creditAmount", "transactionAmount"):
                            observe(key, posting)
    projected = ("balance", "postedAmount", "debitAmount", "creditAmount")
    conflicts = []
    for index, left in enumerate(projected):
        a = {v for v in fields[left] if v.startswith("currency_group_")}
        if len(a) > 1:
            conflicts.append(left + ":within_field")
        for right in projected[index + 1:]:
            b = {v for v in fields[right] if v.startswith("currency_group_")}
            if a and b and len(a | b) > 1:
                conflicts.append(left + ":" + right)
    return {key: ", ".join(sorted(values)) or "not_observed" for key, values in fields.items()} | {
        "conflict": ", ".join(conflicts) or "none_observed",
        "inheritance": "not_applied"}


def pagination_diagnostic(source, requested_offset):
    """Allowlisted structural metadata only; never traverse or copy postings."""
    def scalar(value):
        if type(value) is bool:
            return value
        if type(value) is int and 0 <= value <= 1_000_000_000:
            return value
        return "invalid_type_or_range"

    result = {"requested_offset": scalar(requested_offset),
              "offset_path": "reservationFolioInformation.folioWindows[].offset"}
    for key in ("offset", "limit", "count", "totalResults", "totalPages", "hasMore",
                "emptyWindow", "emptyFolio", "billingSummary"):
        result[key] = scalar(source[key]) if key in source else "absent"
    for key in ("folios",):
        value = source.get(key)
        result[key] = "array" if isinstance(value, list) else "absent" if key not in source else "invalid_type"
    result["offset_matches_request"] = (
        type(source.get("offset")) is int and source["offset"] == requested_offset
        if "offset" in source else "absent")
    return result


def capture_structure(payload, reservation_id):
    """Closed structural summary; no projection, identities or financial values.

    Collection lengths describe containers only, never contractual row coverage.
    Work/output is bounded independently of the HTTP byte limit.
    """
    info = payload.get("reservationFolioInformation") if isinstance(payload, dict) else None
    reservation = info.get("reservationInfo") if isinstance(info, dict) else None
    if (not isinstance(reservation, dict) or reservation.get("hotelId") != "SANDYL"
            or internal_id(reservation) != reservation_id):
        raise FolioError("Diagnostic reservation/hotel identity mismatch.")

    def collection(container, key):
        if key not in container:
            return {"type": "absent", "length": "unknown"}
        value = container[key]
        kind = ("null" if value is None else "array" if isinstance(value, list)
                else "object" if isinstance(value, dict) else "invalid_type")
        return {"type": kind, "length": len(value) if isinstance(value, list) else "unknown"}

    windows = info.get("folioWindows")
    result = {"requested_offset": 0, "requested_limit": 20,
              "window_filter_present": False, "fetch_profile_matches_manifest": True,
              "warnings_present": bool(payload.get("warnings")),
              "history_present": "folioHistory" in info,
              "windows": collection(info, "folioWindows"),
              "completeness": "unproven", "continuation_allowed": False,
              "pdf_allowed": False, "window_details": []}
    if not isinstance(windows, list):
        result["structure_anomaly"] = True
        return result
    if len(windows) > 64:
        raise FolioError("Diagnostic structural limit exceeded.")
    remaining = 1024
    for source in windows:
        if not isinstance(source, dict):
            result["structure_anomaly"] = True
            continue
        # Unknown confidentiality is withheld just like a restricted window.
        if source.get("confidential", False) is not False:
            result["restricted_or_invalid_window_present"] = True
            continue
        d = pagination_diagnostic(source, 0)
        for key in ("offset", "limit", "count", "totalResults", "totalPages"):
            value = source.get(key)
            d[key] = ("absent" if key not in source else "null" if value is None
                      else value if type(value) is int and 0 <= value <= 1_000_000_000
                      else "invalid_type_or_range")
        for key in ("hasMore", "emptyWindow", "emptyFolio", "billingSummary"):
            value = source.get(key)
            d[key] = ("absent" if key not in source else "null" if value is None
                      else value if type(value) is bool else "invalid_type_or_range")
        d["window_ordinal"] = len(result["window_details"]) + 1
        d["folios_collection"] = collection(source, "folios")
        d["postings_collections"] = []
        folios = source.get("folios")
        if isinstance(folios, list):
            remaining -= len(folios)
            if remaining < 0:
                raise FolioError("Diagnostic structural limit exceeded.")
            for folio in folios:
                d["postings_collections"].append(
                    collection(folio, "postings") if isinstance(folio, dict)
                    else {"type": "invalid_type", "length": "unknown"})
        d["metadata_anomaly"] = any(d[k] in ("absent", "null", "invalid_type_or_range")
                                      for k in ("offset", "limit", "totalResults", "totalPages"))
        d["completeness"] = "unproven"
        result["window_details"].append(d)
    return result


def project_folios(payload, reservation_id, *, offset=0, selected_window=None):
    try:
        return _project_folios(payload, reservation_id, offset=offset, selected_window=selected_window)
    except FolioError as exc:
        # Diagnostics are released only after the same hotel/reservation checks.
        info = payload.get("reservationFolioInformation") if isinstance(payload, dict) else None
        reservation = info.get("reservationInfo") if isinstance(info, dict) else None
        windows = info.get("folioWindows") if isinstance(info, dict) else None
        if isinstance(reservation, dict) and reservation.get("hotelId") == "SANDYL" and isinstance(windows, list):
            try:
                matched = internal_id(reservation) == reservation_id
            except FolioError:
                matched = False
            if matched:
                exc.pagination_diagnostics = tuple(
                    pagination_diagnostic(source, offset) for source in windows
                    if isinstance(source, dict) and source.get("confidential", False) is False
                    and (selected_window is None or source.get("folioWindowNo") == selected_window))
                exc.currency_diagnostics = tuple(
                    currency_diagnostic(source) for source in windows
                    if isinstance(source, dict) and source.get("confidential", False) is False
                    and (selected_window is None or source.get("folioWindowNo") == selected_window))
        raise


def _project_folios(payload, reservation_id, *, offset=0, selected_window=None):
    if not isinstance(payload, dict) or payload.get("warnings"):
        raise FolioError("Folio response is malformed or contains warnings; completeness not established.")
    info = payload.get("reservationFolioInformation")
    if not isinstance(info, dict):
        raise FolioError("Missing reservationFolioInformation; not an empty folio result.")
    reservation = info.get("reservationInfo")
    if not isinstance(reservation, dict) or reservation.get("hotelId") != "SANDYL" or internal_id(reservation) != reservation_id:
        raise FolioError("Folio reservation/hotel identity does not match the request.")
    windows = info.get("folioWindows")
    if not isinstance(windows, list):
        raise FolioError("Missing folioWindows; not an empty folio result.")
    result = []
    seen = set()
    for source in windows:
        if not isinstance(source, dict) or type(source.get("folioWindowNo")) is not int:
            raise FolioError("Invalid folio window identity.")
        number = source["folioWindowNo"]
        if number in seen or selected_window is not None and number != selected_window:
            raise FolioError("Duplicate or unexpected folio window.")
        seen.add(number)
        confidential = source.get("confidential", False)
        if type(confidential) is not bool:
            raise FolioError("Invalid confidentiality flag.")
        window = Window(number, confidential=confidential)
        if confidential:
            window.blocked = True
            result.append(window)
            continue
        window.balance = money(source.get("balance"))
        currencies = {window.balance[1]} if window.balance else set()
        folios = source.get("folios")
        # Oracle may omit the optional folios collection for an explicitly empty
        # window. Absence alone never establishes that there are no postings.
        if folios is None and source.get("emptyWindow") is True:
            folios = []
        if not isinstance(folios, list):
            raise FolioError("Missing folios collection without an explicit emptyWindow flag; postings not validated.")
        transaction_ids = set()
        for folio in folios:
            if not isinstance(folio, dict) or not isinstance(folio.get("postings"), list):
                raise FolioError("Missing postings collection; not an empty transaction result.")
            for posting in folio["postings"]:
                if not isinstance(posting, dict):
                    raise FolioError("Invalid posting row.")
                row = {"Folio": folio.get("folioNoWithPrefix", folio.get("folioNo")),
                       "Transaction": posting.get("transactionNo"), "Date": posting.get("transactionDate"),
                       "Code": posting.get("transactionCode"), "Description": posting.get("transactionDescription")}
                if any(value is not None and (isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal))) for value in row.values()):
                    raise FolioError("Unexpected structured value in a display field; projection stopped.")
                tid = row["Transaction"]
                if isinstance(tid, bool) or not isinstance(tid, (str, int, float, Decimal)) or str(tid) in transaction_ids:
                    raise FolioError("Missing or duplicate transaction identity; rows not silently discarded.")
                transaction_ids.add(str(tid))
                for label, key in (("Posted amount", "postedAmount"), ("Debit", "debitAmount"), ("Credit", "creditAmount")):
                    observed = money(posting.get(key))
                    row[label] = observed[0] if observed else None
                    if observed:
                        currencies.add(observed[1])
                if all(row[key] is None for key in ("Posted amount", "Debit", "Credit")):
                    raise FolioError("Posting has no documented currency amount.")
                window.rows.append(row)
        if len(currencies) > 1:
            raise FolioError("Mixed currencies in one window; no totals or PDF generated.")
        window.currency = next(iter(currencies), None)
        more = source.get("hasMore", False)  # Contract: absent means all rows fetched.
        if type(more) is not bool:
            raise FolioError("Invalid pagination flag.")
        for key in ("offset", "limit", "count", "totalResults", "totalPages"):
            if key in source and (type(source[key]) is not int or source[key] < 0):
                raise FolioError("Invalid pagination metadata.")
        if source.get("offset", offset) != offset:
            raise FolioError("Returned folio offset differs from the requested offset.")
        if more:
            limit = source.get("limit")
            if not window.rows or type(limit) is not int or limit <= 0:
                raise FolioError("Pagination cannot safely advance.")
            window.next_offset = offset + limit
        # A finished page alone does not establish a usable financial snapshot.
        # Require the reported window balance, including for explicitly empty windows.
        window.complete = not more and window.balance is not None
        if window.balance is None:
            window.blocked = True
        if not window.rows and window.balance is not None and window.balance[0] != 0:
            window.blocked = True
            window.complete = False
        if source.get("billingSummary") is True:
            window.blocked = True
            window.complete = False
        result.append(window)
    if selected_window is not None and len(result) != 1:
        raise FolioError("Requested window was not returned.")
    return result


def append_page(previous, page):
    if previous.number != page.number or previous.currency != page.currency or previous.blocked or page.blocked:
        raise FolioError("Window scope/currency changed during pagination.")
    old = {str(row["Transaction"]) for row in previous.rows}
    if any(str(row["Transaction"]) in old for row in page.rows):
        raise FolioError("Repeated transaction page; previous rows remain incomplete.")
    previous.rows.extend(page.rows)
    previous.balance = page.balance
    previous.complete, previous.next_offset = page.complete, page.next_offset
    return previous


class FolioReader:
    def __init__(self, client: OhipClient, access: AccessContext):
        validate_target(client.config, access)
        self.client, self.access = client, access
        self.audit = []

    def get(self, path, params):
        validate_target(self.client.config, self.access)
        try:
            validate_request("GET", GATEWAY + path)
        except OhipError:
            raise FolioSystemicError("Folio HTTP target denied.", category="configuration") from None
        endpoint = endpoint_name(path)
        token = self.client.get_access_token()
        response = None
        try:
            response = self.client.session.get(GATEWAY + path,
                headers=self.client._reservation_headers(token, str(uuid.uuid4())),
                params=params, timeout=self.client.timeout, allow_redirects=False, stream=True)
            self.audit.append({"stage": "CSH" if path.startswith("/csh/") else "FOF" if path.startswith("/fof/") else "RSV", "http_status": response.status_code})
            if response.status_code == 204:
                raise FolioError("HTTP 204: no representation returned; no error or completeness inferred.")
            if response.status_code != 200:
                raise FolioSystemicError(f"Read request failed with HTTP {response.status_code}; body withheld.", category=http_category(response.status_code), http_status=response.status_code, endpoint=endpoint)
            if "application/json" not in response.headers.get("Content-Type", "").lower():
                raise FolioError("Unexpected response Content-Type.")
            chunks, size = [], 0
            for block in response.iter_content(16384):
                size += len(block)
                if size > 2 * 1024 * 1024:
                    raise FolioError("Read response exceeds the size limit.")
                chunks.append(block)
            import json
            return json.loads(b"".join(chunks), parse_float=Decimal)
        except requests.exceptions.SSLError:
            raise FolioSystemicError("TLS validation failed.", category="connectivity", endpoint=endpoint) from None
        except requests.exceptions.Timeout:
            raise FolioSystemicError("Read request timed out; no retry performed.", category="timeout", endpoint=endpoint) from None
        except requests.exceptions.ConnectionError:
            raise FolioSystemicError("DNS/connection failed.", category="connectivity", endpoint=endpoint) from None
        except (ValueError, requests.RequestException) as exc:
            raise FolioSystemicError("Invalid response or transport failure; body withheld.", category="invalid_response_contract" if isinstance(exc, ValueError) else "connectivity", endpoint=endpoint, http_status=response.status_code if response is not None else None) from None
        finally:
            if response is not None:
                response.close()

    def search(self, *, confirmation=None, in_house=False):
        if bool(confirmation) == bool(in_house):
            raise FolioError("Use a confirmation or a bounded InHouse search.")
        params = {"limit": 1 if in_house else 2, "offset": 0, "recentlyAccessed": "false"}
        if in_house:
            params["searchType"] = "InHouse"
        else:
            params["confirmationNumberList"] = [identifier(confirmation)]
        payload = self.get("/rsv/v1/hotels/SANDYL/reservations", params)
        envelope = payload.get("reservations") if isinstance(payload, dict) else None
        records = envelope.get("reservationInfo") if isinstance(envelope, dict) else None
        if not isinstance(records, list) or payload.get("warnings"):
            raise FolioError("Reservation response mismatch/warnings; not an empty search result.")
        if len(records) > params["limit"]:
            raise FolioError("Reservation search exceeded the requested limit.")
        for row in records:
            if not isinstance(row, dict) or row.get("hotelId") != "SANDYL":
                raise FolioError("Reservation hotel mismatch.")
            internal_id(row)
            if confirmation:
                matches = [v.get("id") for v in row["reservationIdList"] if v.get("type") == "Confirmation"]
                if matches != [confirmation]:
                    raise FolioError("Returned confirmation does not match the search.")
        if confirmation and (len(records) > 1 or envelope.get("hasMore", False) is not False):
            raise FolioError("Confirmation search is ambiguous or incomplete.")
        return records

    def capture_first_page(self, reservation_id):
        """Explicit diagnostic only: one CSH attempt per reader, no continuation.

        Caller resolves the uniquely matching confirmation with search first.
        The result is not a Window and cannot be used for financial export.
        """
        validate_target(self.client.config, self.access)
        identifier(reservation_id)
        if getattr(self, "_capture_attempted", False):
            raise FolioError("Diagnostic first-page budget exhausted.")
        self._capture_attempted = True
        params = [("fetchInstructions", value) for value in FETCH]
        params += [("summaryOnly", "false"), ("guestPayOnly", "false"),
                   ("includeFolioHistory", "false"), ("limit", 20), ("offset", 0)]
        payload = self.get("/csh/v1/hotels/SANDYL/reservations/" +
                           quote(reservation_id, safe="") + "/folios", params)
        return capture_structure(payload, reservation_id)

    def folios(self, reservation_id, *, window=None, offset=0):
        identifier(reservation_id)
        if type(offset) is not int or offset < 0 or window is not None and (type(window) is not int or window < 1):
            raise FolioError("Invalid window pagination criteria.")
        params = [("fetchInstructions", value) for value in FETCH]
        params += [("summaryOnly", "false"), ("guestPayOnly", "false"), ("includeFolioHistory", "false"), ("limit", 20), ("offset", offset)]
        if window is not None:
            params.append(("folioWindowNo", window))
        payload = self.get("/csh/v1/hotels/SANDYL/reservations/" + quote(reservation_id, safe="") + "/folios", params)
        try:
            return project_folios(payload, reservation_id, offset=offset, selected_window=window)
        except FolioError as exc:
            # Session-local UI audit only; no logging or response persistence.
            self.audit.extend({"stage": "pagination_diagnostic", "window_ordinal": index, **diagnostic}
                              for index, diagnostic in enumerate(getattr(exc, "pagination_diagnostics", ()), 1))
            self.audit.extend({"stage": "currency_diagnostic", "window_ordinal": index, **diagnostic}
                              for index, diagnostic in enumerate(getattr(exc, "currency_diagnostics", ()), 1))
            raise
