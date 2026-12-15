"""Closed vocabulary only: never copy remote text, URLs or exception messages."""
CATEGORIES = frozenset({"authentication", "authorization", "rate_limit", "timeout",
    "connectivity", "upstream", "invalid_response_contract", "discovery_incomplete",
    "budget_exhausted", "unexpected", "configuration", "http_error"})
CAPTURE_SUBCATEGORIES = frozenset({
    "invalid_response_contract", "missing_reservation_folio_information",
    "invalid_type", "empty_list", "multiple_elements", "reservation_identity_mismatch",
    "invalid_window_inventory", "window_identity_mismatch", "no_accessible_windows",
    "window_unavailable", "payee_scope_mismatch", "capture_scope_changed",
    "confirmation_invalid", "window_capture_incomplete",
})
ENDPOINTS = frozenset({"oauth_token", "reservations", "reservation_folios",
    "transactions", "arrangements", "profile", "folio_history", "transaction_details", "unknown"})


def endpoint_name(path):
    # Input is a validated path; output never includes identifiers or query values.
    if path == "/oauth/v1/tokens": return "oauth_token"
    if path == "/rsv/v1/hotels/SANDYL/reservations": return "reservations"
    if path == "/csh/v1/hotels/SANDYL/folioHistory": return "folio_history"
    if path == "/csh/v1/hotels/SANDYL/transactions": return "transactions"
    if path == "/csh/v1/hotels/SANDYL/transactionDetails": return "transaction_details"
    if path == "/fof/config/v1/folioArrangementCodes": return "arrangements"
    if path.startswith("/crm/v1/profiles/"): return "profile"
    if path.startswith("/csh/v1/hotels/SANDYL/reservations/") and path.endswith("/folios"):
        return "reservation_folios"
    return "unknown"


def http_category(status):
    if status == 401: return "authentication"
    if status == 403: return "authorization"
    if status == 429: return "rate_limit"
    if 500 <= status <= 599: return "upstream"
    return "http_error"


class SafeOhipMetadata:
    def __init__(self, message, *, category="unexpected", http_status=None, endpoint="unknown"):
        self.category = category if isinstance(category, str) and category in CATEGORIES else "unexpected"
        self.http_status = http_status if type(http_status) is int and 100 <= http_status <= 599 else None
        self.endpoint = endpoint if isinstance(endpoint, str) and endpoint in ENDPOINTS else "unknown"
        super().__init__(message)


def safe_metadata(exc):
    # Revalidate at the output boundary, even if an exception was mutated.
    category = getattr(exc, "category", None)
    endpoint = getattr(exc, "endpoint", None)
    status = getattr(exc, "http_status", None)
    return dict(category=category if isinstance(category, str) and category in CATEGORIES else "unexpected",
                endpoint=endpoint if isinstance(endpoint, str) and endpoint in ENDPOINTS else "unknown",
                http_status=status if type(status) is int and 100 <= status <= 599 else None)
