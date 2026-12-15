"""Offline bridge to the existing Guest Folios session; never creates a client."""
from services.folio_alternative_diagnostic import readiness
from services.guest_folios_ohip import FolioError


def session_readiness(property_code):
    """Reauthorize each invocation, retain no state and return closed metadata.

    Invoked only by the explicit local diagnostic button. No configuration loader,
    OAuth, reader constructor, transport invocation or response body is needed.
    """
    from modules.reports import ohip_folios as ui

    try:
        config, access = ui.authorized_context(property_code, local_only=True)
        reader = ui.st.session_state.get("live_folio_reader")
        if reader is None:
            # CSH capture intentionally closes its temporary reader. Local
            # authorization is independent of a retained OHIP transport.
            return {"local_authorization": "verified", "reader": "unavailable",
                    "target": "unverified", "network_allowed": False,
                    "pdf_allowed": False}
        scope = (access.subject_id, access.hotel_id, ui.get_active_client_code())
        if (reader is None or reader.access != access
                or ui.st.session_state.get("live_folio_scope") != scope):
            raise FolioError("Diagnostic session unavailable.")
        target = reader.client.config
        if (config.get("ohip", {}).get("hotel_id") != target.hotel_id
                or config.get("reports", {}).get("property_code") != target.hotel_id):
            raise FolioError("Diagnostic session unavailable.")
        return readiness(target, access) | {"local_authorization": "verified",
                                            "reader": "matched", "target": "verified"}
    except Exception:
        # Never propagate session/configuration/provider exception details.
        raise FolioError("Offline diagnostic access/session unavailable.") from None


def execute_med_report(*args, **kwargs):
    """Permanent local stop for this preparation, including explicit requests.

    No enable flag or transport callback can bypass the unresolved Oracle gate.
    Do not inspect, retain or stringify arguments (they may contain secrets).
    """
    raise FolioError("MEDCFG blocked: effects, entitlement and document selection unresolved.")
