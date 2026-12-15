"""Pure bounded response inspection; no transport, credentials or document output.

Prepared for synthetic tests only. execute_med_report remains unconditional.
PDF magic is evidence of a header, never of validity, identity or completeness.
"""
import base64
import binascii
import json

MAX_BODY = 2 * 1024 * 1024


def inspect_response(status, content_type, body):
    result = {"http_status": status if type(status) is int and 100 <= status <= 599 else "invalid",
              "result": "rejected", "pdf_field": "unchecked",
              "base64": "unchecked", "pdf_signature": "unchecked",
              "identity": "unverified", "document_selection": "unverified",
              "network_allowed": False, "pdf_allowed": False}
    if (type(status) is not int or status != 200 or type(body) is not bytes
            or len(body) > MAX_BODY or type(content_type) is not str
            or content_type.split(";", 1)[0].strip().lower() != "application/json"):
        return result
    try:
        def unique_object(pairs):
            obj = {}
            for key, value in pairs:
                if key in obj:
                    raise ValueError("Duplicate JSON field")
                obj[key] = value
            return obj

        payload = json.loads(body, object_pairs_hook=unique_object)
        if type(payload) is not dict or type(payload.get("folio")) is not dict:
            return result
        result["warnings"] = "present" if "warnings" in payload else "absent"
        value = payload["folio"].get("folio")
        result["pdf_field"] = "string" if type(value) is str else "absent_or_invalid"
        if type(value) is not str or not value:
            return result
        decoded = base64.b64decode(value, validate=True)
        # Reject noncanonical padding/unused bits as well as invalid alphabet.
        if base64.b64encode(decoded).decode("ascii") != value:
            result["base64"] = "invalid"
            return result
        result["base64"] = "valid"
        result["pdf_signature"] = "present" if decoded.startswith(b"%PDF-") else "absent"
        result["result"] = "header_observed" if decoded.startswith(b"%PDF-") else "rejected"
        return result
    except (ValueError, UnicodeError, RecursionError, binascii.Error):
        if result["pdf_field"] == "string":
            result["base64"] = "invalid"
        return result
