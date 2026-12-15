from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

import requests

from services.ohip_config import OhipConfig


from services.ohip_diagnostics import SafeOhipMetadata, http_category


class OhipError(SafeOhipMetadata, RuntimeError):
    """An OHIP request failed without exposing credentials or guest data."""


def _authentication_failure_hint(response: requests.Response) -> str:
    """Classify known Oracle OAuth errors without logging the response body."""
    response_text = str(getattr(response, "text", "") or "").lower()

    if "enterprise id is required" in response_text:
        return "Oracle did not receive a valid enterpriseId header"
    if "failed to authenticate application" in response_text:
        return "Oracle rejected the application credentials or authentication scheme"
    if "invalid_client" in response_text:
        return "Oracle rejected the client ID or client secret"
    if "invalid_grant_type_or_scope" in response_text:
        return "Oracle rejected the OAuth grant type or scope"
    return "Oracle rejected the OAuth credentials"


@dataclass(frozen=True)
class OhipResult:
    status_code: int
    request_id: str
    records: list[dict[str, Any]]


class OhipClient:
    def __init__(
        self,
        config: OhipConfig,
        *,
        session: requests.Session | None = None,
        timeout: tuple[float, float] = (10.0, 45.0),
    ) -> None:
        self.config = config
        self.session = session or requests.Session()
        self.timeout = timeout
        self._access_token: str | None = None
        self._token_expires_at = 0.0

    def get_access_token(self) -> str:
        now = time.monotonic()
        if self._access_token and now < self._token_expires_at:
            return self._access_token

        request_id = str(uuid.uuid4())
        try:
            response = self.session.post(
                f"{self.config.gateway_url}/oauth/v1/tokens",
                auth=(self.config.client_id, self.config.client_secret),
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/x-www-form-urlencoded",
                    "enterpriseId": self.config.enterprise_id,
                    "x-app-key": self.config.application_key,
                    "X-Request-Id": request_id,
                },
                data={
                    "grant_type": "client_credentials",
                    "scope": self.config.scope,
                },
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise OhipError(
                "OHIP authentication could not connect "
                f"({type(exc).__name__}; request {request_id}).",
                category="timeout" if isinstance(exc, requests.Timeout) else "connectivity", endpoint="oauth_token"
            ) from None

        if response.status_code != 200:
            hint = _authentication_failure_hint(response)
            raise OhipError(
                "OHIP authentication failed with HTTP "
                f"{response.status_code}: {hint} (request {request_id}).",
                category=http_category(response.status_code) if response.status_code in (401,403,429) or response.status_code >= 500 else "authentication",
                http_status=response.status_code, endpoint="oauth_token"
            )

        try:
            payload = response.json()
            token = payload["access_token"]
            if not isinstance(token, str) or any(ord(c) < 33 or ord(c) > 126 for c in token):
                raise ValueError("invalid token")
            expires_in = max(int(payload.get("expires_in", 3600)), 1)
        except (KeyError, TypeError, ValueError) as exc:
            raise OhipError(
                f"OHIP authentication returned an invalid response (request {request_id}).",
                category="invalid_response_contract", endpoint="oauth_token", http_status=response.status_code
            ) from None

        if not token:
            raise OhipError(
                f"OHIP authentication returned an empty token (request {request_id}).",
                category="invalid_response_contract", endpoint="oauth_token", http_status=response.status_code
            )

        self._access_token = token
        # Oracle recommends renewal before the JWT expires. Keep a two-minute
        # safety window while still caching the token on this reusable client.
        self._token_expires_at = now + max(expires_in - 120, 1)
        return token

    def clear_access_token(self) -> None:
        self._access_token = None
        self._token_expires_at = 0.0

    def get_business_date(self) -> date:
        """Return the hotel's current open OPERA business date."""
        request_id = str(uuid.uuid4())
        token = self.get_access_token()
        url = (
            f"{self.config.gateway_url}/bof/v1/hotels/"
            f"{self.config.hotel_id}/businessDate"
        )
        try:
            response = self.session.get(
                url,
                headers=self._reservation_headers(token, request_id),
                timeout=self.timeout,
            )
            if response.status_code == 401:
                self.clear_access_token()
                token = self.get_access_token()
                response = self.session.get(
                    url,
                    headers=self._reservation_headers(token, request_id),
                    timeout=self.timeout,
                )
        except requests.RequestException as exc:
            raise OhipError(
                f"OHIP business date could not connect (request {request_id})."
            ) from exc

        if response.status_code != 200:
            raise OhipError(
                "OHIP business date failed with HTTP "
                f"{response.status_code} (request {request_id})."
            )
        try:
            payload = response.json()
            hotels = payload.get("hotels")
            if not isinstance(hotels, list):
                raise ValueError("hotels is not a list")
            hotel = next(
                (
                    item
                    for item in hotels
                    if isinstance(item, dict)
                    and str(item.get("hotelId") or "").upper()
                    == self.config.hotel_id.upper()
                ),
                None,
            )
            if hotel is None:
                hotel = next((item for item in hotels if isinstance(item, dict)), None)
            if hotel is None:
                raise ValueError("hotel business date is missing")
            return date.fromisoformat(str(hotel["businessDate"]).strip())
        except (KeyError, TypeError, ValueError) as exc:
            raise OhipError(
                f"OHIP business date returned an invalid response (request {request_id})."
            ) from exc

    def _reservation_headers(self, token: str, request_id: str) -> dict[str, str]:
        return {
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "x-app-key": self.config.application_key,
            "x-hotelid": self.config.hotel_id,
            "X-Request-Id": request_id,
        }

    def search_reservations(
        self,
        *,
        search_type: str,
        start_date: date | None = None,
        end_date: date | None = None,
        limit: int = 200,
        offset: int = 0,
    ) -> OhipResult:
        if search_type not in {"Arrival", "Departure", "InHouse", "CheckedOut"}:
            raise ValueError(
                "search_type must be Arrival, Departure, InHouse, or CheckedOut"
            )
        body = {
            "searchType": search_type,
            "limit": min(max(int(limit), 1), 200),
            "offset": max(int(offset), 0),
        }
        if search_type in {"Arrival", "Departure", "CheckedOut"}:
            if start_date is None or end_date is None:
                raise ValueError(
                    "start_date and end_date are required for arrivals and departures"
                )
            if start_date > end_date:
                raise ValueError("start_date cannot be later than end_date")
            prefix = "departure" if search_type == "CheckedOut" else search_type.lower()
            body[f"{prefix}StartDate"] = start_date.isoformat()
            body[f"{prefix}EndDate"] = end_date.isoformat()
        if search_type in {"InHouse", "CheckedOut"}:
            return self._reservation_get_search(body)
        return self._reservation_search(body)

    def _reservation_get_search(self, params: dict[str, Any]) -> OhipResult:
        """Use OHIP getReservations for operational status searches."""
        request_id = str(uuid.uuid4())
        token = self.get_access_token()
        try:
            response = self.session.get(
                f"{self.config.gateway_url}/rsv/v1/hotels/"
                f"{self.config.hotel_id}/reservations",
                headers=self._reservation_headers(token, request_id),
                params=params,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise OhipError(
                f"OHIP reservation search could not connect (request {request_id})."
            ) from exc

        if response.status_code == 204:
            return OhipResult(204, request_id, [])
        if response.status_code != 200:
            raise OhipError(
                "OHIP reservation search failed with HTTP "
                f"{response.status_code} (request {request_id}).",
                category=http_category(response.status_code),
                http_status=response.status_code, endpoint="reservations",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise OhipError(
                f"OHIP reservation search returned invalid JSON (request {request_id})."
            ) from exc
        return OhipResult(
            response.status_code,
            response.headers.get("X-Request-Id", request_id),
            extract_reservation_records(payload),
        )

    def _reservation_search(self, body: dict[str, Any]) -> OhipResult:
        request_id = str(uuid.uuid4())
        token = self.get_access_token()
        try:
            response = self.session.post(
                f"{self.config.gateway_url}/rsv/v1/hotels/"
                f"{self.config.hotel_id}/reservations/searches",
                headers={
                    **self._reservation_headers(token, request_id),
                    "Content-Type": "application/json",
                },
                json=body,
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise OhipError(
                f"OHIP reservation search could not connect (request {request_id})."
            ) from exc

        if response.status_code == 204:
            return OhipResult(204, request_id, [])
        if response.status_code != 200:
            raise OhipError(
                "OHIP reservation search failed with HTTP "
                f"{response.status_code} (request {request_id}).",
                category=http_category(response.status_code),
                http_status=response.status_code, endpoint="reservations",
            )

        try:
            payload = response.json()
        except ValueError as exc:
            raise OhipError(
                f"OHIP reservation search returned invalid JSON (request {request_id})."
            ) from exc

        return OhipResult(
            response.status_code,
            response.headers.get("X-Request-Id", request_id),
            extract_reservation_records(payload),
        )

    def get_room_type_descriptions(self) -> dict[str, str]:
        """Read the property's room type catalog, including inactive codes."""
        url = f"{self.config.gateway_url}/rm/config/v1/hotels/{self.config.hotel_id}/roomTypes"
        token = self.get_access_token()
        descriptions: dict[str, str] = {}
        offset = 0
        while True:
            request_id = str(uuid.uuid4())
            try:
                response = self.session.get(
                    url,
                    headers=self._reservation_headers(token, request_id),
                    params={"limit": 100, "offset": offset},
                    timeout=self.timeout,
                )
                if response.status_code == 204:
                    return descriptions
                response.raise_for_status()
                payload = response.json()
            except (requests.RequestException, ValueError) as exc:
                raise OhipError(f"OHIP room type catalog unavailable (request {request_id}).") from exc
            rows = [
                row for group in payload.get("roomTypesSummary", [])
                for row in group.get("roomTypeSummary", [])
            ]
            for row in rows:
                code = row.get("roomType")
                description = row.get("shortDescription")
                if code and description:
                    descriptions[code.strip().upper()] = " ".join(description.split())
            if not payload.get("hasMore"):
                return descriptions
            if not rows:
                raise OhipError("OHIP room type catalog returned an empty intermediate page.")
            offset += len(rows)

    def get_reservation(self, reservation_id: str) -> OhipResult:
        reservation_id = str(reservation_id).strip()
        if not reservation_id:
            raise ValueError("reservation_id is required")

        request_id = str(uuid.uuid4())
        token = self.get_access_token()
        url = (
            f"{self.config.gateway_url}/rsv/v1/hotels/"
            f"{self.config.hotel_id}/reservations/{reservation_id}"
        )
        try:
            response = self.session.get(
                url,
                headers=self._reservation_headers(token, request_id),
                params={
                    "fetchInstructions": [
                        "Reservation",
                        "AccompanyingGuestProfile",
                        "AccompanyingGuestRelationship",
                    ]
                },
                timeout=self.timeout,
            )
            if response.status_code == 401:
                self.clear_access_token()
                token = self.get_access_token()
                response = self.session.get(
                    url,
                    headers=self._reservation_headers(token, request_id),
                    params={
                        "fetchInstructions": [
                            "Reservation",
                            "AccompanyingGuestProfile",
                            "AccompanyingGuestRelationship",
                        ]
                    },
                    timeout=self.timeout,
                )
        except requests.RequestException as exc:
            raise OhipError(
                f"OHIP reservation detail could not connect (request {request_id})."
            ) from exc

        if response.status_code == 204:
            return OhipResult(204, request_id, [])
        if response.status_code != 200:
            raise OhipError(
                "OHIP reservation detail failed with HTTP "
                f"{response.status_code} (request {request_id}).",
                category=http_category(response.status_code),
                http_status=response.status_code, endpoint="reservations",
            )
        try:
            payload = response.json()
        except ValueError as exc:
            raise OhipError(
                f"OHIP reservation detail returned invalid JSON (request {request_id})."
            ) from exc

        return OhipResult(
            response.status_code,
            response.headers.get("X-Request-Id", request_id),
            extract_detailed_reservations(payload),
        )

    def get_profile_stay_totals(
        self, profile_id: str, stay_to: date | None = None
    ) -> tuple[int | None, int | None]:
        """Return completed stays and room nights for one guest at this hotel."""
        profile_id = str(profile_id).strip()
        if not profile_id:
            raise ValueError("profile_id is required")

        token = self.get_access_token()

        def get_payload(url: str, params: dict[str, Any]) -> Any | None:
            nonlocal token
            request_id = str(uuid.uuid4())
            try:
                response = self.session.get(
                    url,
                    headers=self._reservation_headers(token, request_id),
                    params=params,
                    timeout=self.timeout,
                )
                if response.status_code == 401:
                    self.clear_access_token()
                    token = self.get_access_token()
                    response = self.session.get(
                        url,
                        headers=self._reservation_headers(token, request_id),
                        params=params,
                        timeout=self.timeout,
                    )
            except requests.RequestException as exc:
                raise OhipError(
                    "OHIP profile statistics could not connect "
                    f"(request {request_id})."
                ) from exc

            if response.status_code == 204:
                return None
            if response.status_code != 200:
                raise OhipError(
                    "OHIP profile statistics failed with HTTP "
                    f"{response.status_code} (request {request_id})."
                )
            try:
                return response.json()
            except ValueError as exc:
                raise OhipError(
                    "OHIP profile statistics returned invalid JSON "
                    f"(request {request_id})."
                ) from exc

        history_url = (
            f"{self.config.gateway_url}/crm/v1/profiles/"
            f"{profile_id}/stayHistory"
        )
        history_payload = get_payload(
            history_url,
            {
                "hotelId": self.config.hotel_id,
                "fetchInstructions": "HistoryReservation",
                "limit": 200,
                "markAsRecentlyAccessed": False,
            },
        )
        first_stay = extract_first_completed_stay_date(
            history_payload, self.config.hotel_id
        )
        if first_stay is None:
            return 0, 0

        last_date = stay_to or date.today()
        statistics_url = f"{self.config.gateway_url}/crm/v1/profileStatistics"
        base_params = {
            "profileId": profile_id,
            "hotelIds": self.config.hotel_id,
            "reportType": "ProfileStayRecords",
            "summary": "true",
        }
        total_stays = 0
        total_nights = 0
        for year in range(first_stay.year, last_date.year + 1):
            cursor = max(first_stay, date(year, 1, 1))
            year_end = min(last_date, date(year, 12, 31))
            annual_stays = 0
            annual_nights = 0
            while cursor <= year_end:
                window_end = min(cursor + timedelta(days=89), year_end)
                payload = get_payload(
                    statistics_url,
                    {
                        **base_params,
                        "stayFrom": cursor.isoformat(),
                        "stayTo": window_end.isoformat(),
                    },
                )
                stays, nights = extract_profile_stay_totals(
                    payload, self.config.hotel_id
                )
                # The response is explicitly grouped by year. OHIP repeats the
                # same annual summary for each 90-day window in that year.
                annual_stays = max(annual_stays, stays or 0)
                annual_nights = max(annual_nights, nights or 0)
                cursor = window_end + timedelta(days=1)
            total_stays += annual_stays
            total_nights += annual_nights
        return total_stays, total_nights


def extract_reservation_records(payload: Any) -> list[dict[str, Any]]:
    """Extract records from known OHIP reservation response envelopes."""
    if not isinstance(payload, dict):
        return []

    candidates: list[Any] = [
        payload.get("reservationInfo"),
        payload.get("reservations"),
    ]
    reservations = payload.get("reservations")
    if isinstance(reservations, dict):
        candidates.extend(
            (
                reservations.get("reservationInfo"),
                reservations.get("reservation"),
            )
        )

    for candidate in candidates:
        if isinstance(candidate, list):
            return [dict(item) for item in candidate if isinstance(item, dict)]
    return []


def extract_detailed_reservations(payload: Any) -> list[dict[str, Any]]:
    """Extract full reservation records returned by RSV getReservation."""
    if not isinstance(payload, dict):
        return []
    reservations = payload.get("reservations")
    if not isinstance(reservations, dict):
        return []
    records = reservations.get("reservation")
    if isinstance(records, list):
        return [dict(item) for item in records if isinstance(item, dict)]
    if isinstance(records, dict):
        return [dict(records)]
    return []


def extract_first_completed_stay_date(
    payload: Any, hotel_id: str
) -> date | None:
    """Return the oldest completed stay arrival date in CRM history."""
    if not isinstance(payload, dict):
        return None
    stay_details = payload.get("profileStayDetails")
    if not isinstance(stay_details, dict):
        return None
    reservation_lists = stay_details.get("reservationInfoList")
    if not isinstance(reservation_lists, dict):
        return None
    history = reservation_lists.get("historyList")
    if not isinstance(history, dict):
        return None
    reservations = history.get("reservationInfo")
    if isinstance(reservations, dict):
        reservations = [reservations]
    if not isinstance(reservations, list):
        return None

    completed_statuses = {"checkedout", "checked out", "departed"}
    arrivals: list[date] = []
    for reservation in reservations:
        if not isinstance(reservation, dict):
            continue
        if str(reservation.get("hotelId") or "").casefold() != str(
            hotel_id
        ).casefold():
            continue
        status = str(
            reservation.get("computedReservationStatus")
            or reservation.get("reservationStatus")
            or ""
        ).strip().casefold()
        if status not in completed_statuses:
            continue
        room_stay = reservation.get("roomStay")
        if not isinstance(room_stay, dict):
            continue
        try:
            arrivals.append(
                date.fromisoformat(str(room_stay["arrivalDate"])[:10])
            )
        except (KeyError, TypeError, ValueError):
            continue
    return min(arrivals) if arrivals else None


def extract_profile_stay_totals(
    payload: Any, hotel_id: str
) -> tuple[int | None, int | None]:
    """Return OPERA's aggregated Prev. Stays and Prev. Nts. for one hotel."""
    if not isinstance(payload, dict):
        return None, None
    statistic = payload.get("profileStatistic")
    if not isinstance(statistic, dict):
        return None, None
    summary_list = statistic.get("stayStatisticsSummaryList")
    if not isinstance(summary_list, dict):
        return None, None

    yearly = summary_list.get("profileHotelStatisticsbyYearSummary")
    if isinstance(yearly, dict):
        yearly = [yearly]
    if not isinstance(yearly, list):
        yearly = []
    property_specific = bool(yearly)
    if not yearly:
        # With a single hotelIds filter OHIP can return the equivalent summary
        # without repeating hotelId on every year.
        yearly = summary_list.get("profileStatisticsbyYearSummary")
        if isinstance(yearly, dict):
            yearly = [yearly]
        if not isinstance(yearly, list):
            yearly = []

    stays = 0
    nights = 0
    found_stays = False
    found_nights = False
    for year_summary in yearly:
        if not isinstance(year_summary, dict):
            continue
        if property_specific and str(
            year_summary.get("hotelId") or ""
        ).casefold() != str(hotel_id).casefold():
            continue
        stay_details = year_summary.get("stayDetail")
        if isinstance(stay_details, dict):
            stay_details = [stay_details]
        if not isinstance(stay_details, list):
            continue
        for stay_detail in stay_details:
            if not isinstance(stay_detail, dict):
                continue
            try:
                stays += int(stay_detail["totalStays"])
                found_stays = True
            except (KeyError, TypeError, ValueError):
                # roomNights without totalStays belongs to reservation booking
                # statistics, not OPERA's historical stay counters.
                continue
            try:
                nights += int(stay_detail["roomNights"])
                found_nights = True
            except (KeyError, TypeError, ValueError):
                pass

    return (
        stays if found_stays else None,
        nights if found_nights else None,
    )

