"""Read-only WSGI service for the Sandy Lane Excel history connector."""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import re
from datetime import date
from http import HTTPStatus
from urllib.parse import parse_qs
from uuid import UUID

from modules.guest_transportation.daily_planner_excel import (
    DailyPlannerSnapshotNotFound,
    list_daily_planner_history_dates,
    load_daily_planner_history,
)
from services.auth_service import AuthenticationError, _load_profile, module_allowed
from services.settings import get_setting


def _account(authorization: str) -> str | None:
    scheme, _, encoded = authorization.partition(" ")
    if scheme.lower() != "basic" or not encoded or len(encoded) > 512:
        return None
    try:
        username, separator, token = base64.b64decode(encoded, validate=True).decode("ascii").partition(":")
        account = str(UUID(username))
    except ValueError:
        return None
    if not separator or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        return None

    raw = get_setting("DAILY_PLANNER_HISTORY_TOKEN_HASHES", "{}")
    hashes = json.loads(raw)
    if not isinstance(hashes, dict):
        raise ValueError("Invalid history credential configuration")
    expected = hashes.get(account)
    if expected is not None and (
        not isinstance(expected, str) or not re.fullmatch(r"[a-f0-9]{64}", expected)
    ):
        raise ValueError("Invalid history credential configuration")
    digest = hashlib.sha256(token.encode("ascii")).hexdigest()
    valid = hmac.compare_digest(digest, expected or "0" * 64)
    return account if expected and valid else None


def _authorize(account: str) -> bool:
    try:
        profile = _load_profile(account)
    except AuthenticationError:
        return False
    return profile.hotel_id == "SANDYL" and module_allowed(
        profile.role, "guest_transportation", profile.hotel_id, fresh=True
    )


def _get_history(query: str) -> tuple[HTTPStatus, dict]:
    try:
        params = parse_qs(query, strict_parsing=True, keep_blank_values=True, max_num_fields=1)
        value, = params["date"]
        if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
            raise ValueError
        business_date = date.fromisoformat(value)
    except (KeyError, ValueError):
        return HTTPStatus.BAD_REQUEST, {"error": "invalid_date"}
    try:
        snapshot = load_daily_planner_history("sandy_lane", business_date)
    except DailyPlannerSnapshotNotFound:
        return HTTPStatus.NOT_FOUND, {"error": "snapshot_not_found", "business_date": value}
    return HTTPStatus.OK, {"business_date": value, **snapshot}


def application(environ, start_response):
    path = environ.get("PATH_INFO")
    method = environ.get("REQUEST_METHOD")
    headers = [
        ("Content-Type", "application/json; charset=utf-8"),
        ("Cache-Control", "private, no-store"),
        ("Vary", "Authorization"),
        ("X-Content-Type-Options", "nosniff"),
    ]
    try:
        if path not in {"/", "/daily-planner/history", "/daily-planner/history/dates"}:
            status, payload = HTTPStatus.NOT_FOUND, {"error": "not_found"}
        elif method not in ({"GET", "HEAD"} if path == "/" else {"GET"}):
            status, payload = HTTPStatus.METHOD_NOT_ALLOWED, {"error": "method_not_allowed"}
            headers.append(("Allow", "GET, HEAD" if path == "/" else "GET"))
        elif not (account := _account(environ.get("HTTP_AUTHORIZATION", ""))):
            status, payload = HTTPStatus.UNAUTHORIZED, {"error": "authentication_required"}
            headers.append(("WWW-Authenticate", 'Basic realm="Daily Planner History"'))
        elif not _authorize(account):
            status, payload = HTTPStatus.FORBIDDEN, {"error": "access_denied"}
        elif path == "/":
            status, payload = HTTPStatus.OK, {"service": "daily-planner-history"}
        elif path == "/daily-planner/history/dates":
            if environ.get("QUERY_STRING"):
                status, payload = HTTPStatus.BAD_REQUEST, {"error": "unexpected_query"}
            else:
                dates = list_daily_planner_history_dates("sandy_lane")
                status, payload = HTTPStatus.OK, {"dates": [day.isoformat() for day in dates]}
        else:
            status, payload = _get_history(environ.get("QUERY_STRING", ""))
    except Exception as exc:
        # Upstream error messages can contain private response data.
        logging.getLogger(__name__).error("Daily Planner history unavailable (%s)", type(exc).__name__)
        status, payload = HTTPStatus.SERVICE_UNAVAILABLE, {"error": "history_unavailable"}

    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers.append(("Content-Length", str(len(body))))
    start_response(f"{status.value} {status.phrase}", headers)
    return [b"" if method == "HEAD" else body]
