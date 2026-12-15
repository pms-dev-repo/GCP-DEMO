"""Bounded HTTP session used only by the Sandy Lane folio UI.

The budget is cooperative, not a hard DNS/kernel cancellation deadline.
"""
import re
import time
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from services.ohip_client import OhipError
from services.ohip_diagnostics import endpoint_name, http_category

TRANSACTION_DETAIL_PATH = "/csh/v1/hotels/SANDYL/transactionDetails"

GATEWAY = "https://mtcu11pr.hospitality-api.us-ashburn-1.ocs.oraclecloud.com"


def validate_request(method, url):
    parsed = urlsplit(url)
    allowed = (method == "POST" and parsed.path == "/oauth/v1/tokens") or (
        method == "GET" and (
            parsed.path == "/rsv/v1/hotels/SANDYL/reservations"
            or parsed.path == "/csh/v1/hotels/SANDYL/folioHistory"
            or parsed.path == "/csh/v1/hotels/SANDYL/transactions"
            or parsed.path == TRANSACTION_DETAIL_PATH
            or parsed.path == "/fof/config/v1/folioArrangementCodes"
            or re.fullmatch(r"/crm/v1/profiles/[A-Za-z0-9_-]{1,200}", parsed.path)
            or re.fullmatch(r"/csh/v1/hotels/SANDYL/reservations/[A-Za-z0-9_-]{1,200}/folios", parsed.path)
        )
    )
    if (parsed.scheme != "https" or parsed.netloc != urlsplit(GATEWAY).netloc
            or parsed.query or parsed.fragment or not allowed):
        raise OhipError("Folio HTTP target denied.", category="configuration")


class FolioSession(requests.Session):
    """No redirects, retries, environment proxy/CA overrides or body logging."""

    def __init__(self):
        super().__init__()
        self.trust_env = False
        self.mount("https://", HTTPAdapter(max_retries=Retry(
            total=0, connect=0, read=0, redirect=0, status=0, other=0)))

    def resolve_redirects(self, *args, **kwargs):
        # Session.send otherwise reads a 3xx body to build Response.next even
        # with allow_redirects=False. Never consume that unbounded body.
        return iter(())

    def request(self, method, url, **kwargs):
        validate_request(method, url)
        if urlsplit(url).path.startswith('/crm/v1/profiles/'):
            if kwargs.get('params') != {'fetchInstructions': ['Communication']}:
                raise OhipError('Guest contact scope denied.', category='configuration')
        if urlsplit(url).path == "/csh/v1/hotels/SANDYL/transactions":
            # A guest transaction query must never become a hotel-wide search.
            params = kwargs.get("params", {})
            pairs = list(params.items()) if isinstance(params, dict) else list(params)
            ids = [v for k, v in pairs if k == "reservationList"]
            if len(ids) != 1 or not isinstance(ids[0], str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", ids[0]):
                raise OhipError("A single reservation is required for billing retrieval.", category="configuration")
        if urlsplit(url).path == TRANSACTION_DETAIL_PATH:
            params = kwargs.get("params")
            if (not isinstance(params, dict) or params.keys() != {"transactionNo"}
                    or not re.fullmatch(r"[0-9]{1,20}", str(params["transactionNo"]))):
                raise OhipError("A single transaction is required for payment detail.", category="configuration")
        if urlsplit(url).path == "/fof/config/v1/folioArrangementCodes":
            if kwargs.get("params") != {"hotelIds": "SANDYL", "includeTransactionCodes": "true"}:
                raise OhipError("Folio configuration scope denied.", category="configuration")
        # Caller overrides cannot weaken the policy.
        kwargs.update(allow_redirects=False, stream=True, verify=True,
                      timeout=(5.0, 15.0), proxies={})
        endpoint = endpoint_name(urlsplit(url).path)
        started = time.monotonic()
        response = None
        try:
            response = super().request(method, url, **kwargs)
            if time.monotonic() - started >= 30:
                raise OhipError("Folio HTTP time budget exceeded.", category="budget_exhausted", endpoint=endpoint)
            if response.status_code not in (200, 204):
                # No remote error body is consumed or passed to OAuth hints.
                raise OhipError(f"Folio HTTP failed with status {response.status_code}; body withheld.",
                    category="authentication" if endpoint == "oauth_token" and response.status_code == 400 else http_category(response.status_code),
                    http_status=response.status_code, endpoint=endpoint)
            if response.status_code == 204:
                response._content = b""
            else:
                if "application/json" not in response.headers.get("Content-Type", "").lower():
                    raise OhipError("Folio HTTP content type rejected.", category="invalid_response_contract", http_status=response.status_code, endpoint=endpoint)
                limit = 64 * 1024 if method == "POST" else 2 * 1024 * 1024
                chunks, size = [], 0
                for block in response.iter_content(chunk_size=16384):
                    if time.monotonic() - started >= 30:
                        raise OhipError("Folio HTTP time budget exceeded.", category="budget_exhausted", endpoint=endpoint)
                    size += len(block)
                    if size > limit:
                        raise OhipError("Folio HTTP response exceeds byte limit.", category="invalid_response_contract", http_status=response.status_code, endpoint=endpoint)
                    chunks.append(block)
                if time.monotonic() - started >= 30:
                    raise OhipError("Folio HTTP time budget exceeded.", category="budget_exhausted", endpoint=endpoint)
                response._content = b"".join(chunks)
            response._content_consumed = True
            return response
        except requests.RequestException as exc:
            raise OhipError("Folio HTTP transport failed; private details withheld.",
                category="timeout" if isinstance(exc, requests.Timeout) else "connectivity",
                endpoint=endpoint, http_status=response.status_code if response is not None else None) from None
        finally:
            if response is not None:
                response.close()
