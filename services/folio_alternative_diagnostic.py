"""Offline readiness only. No credentials, HTTP, PDF decoding or UI integration."""
from services.guest_folios_ohip import validate_target


def readiness(config, access):
    """Reuse target/access checks; access must come from authorized_context in UI.

    Local permission never establishes Oracle entitlement or safe report effects.
    Do not pass a client or load credential configuration for this diagnostic.
    """
    validate_target(config, access)
    return {
        "contract_version": "26.3.0.0",
        "med_report": "blocked_pending_effects_and_entitlements",
        "csh_history": "blocked_pending_deployed_contract_and_entitlements",
        "network_allowed": False,
        "pdf_allowed": False,
    }

MAX_SYNTHETIC_BODY = 2 * 1024 * 1024


def synthetic_report_metadata(body):
    """Inspect synthetic JSON bytes only; never decode or emit PDF/Base64.

    No live caller is connected. Size budget matches the existing folio HTTP
    ceiling. Output uses fixed vocabulary; remote values/keys never escape.
    Identity and document selection remain unverified even for valid shapes.
    """
    import json

    result = {"status": "rejected", "identity": "unverified",
              "document_selection": "unverified", "pdf_allowed": False}
    if type(body) is not bytes or len(body) > MAX_SYNTHETIC_BODY:
        return result
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeError, RecursionError):
        return result
    if type(payload) is not dict:
        return result
    folio = payload.get("folio")
    if type(folio) is not dict:
        return result
    return result | {"status": "synthetic_structure_only",
                     "pdf_field": "string" if type(folio.get("folio")) is str else "absent_or_invalid",
                     "warnings": "present" if "warnings" in payload else "absent"}
