"""Sandy Lane live folio UI. No remote calls on navigation or ordinary reruns."""
from io import BytesIO
from decimal import Decimal
from xml.sax.saxutils import escape

import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from core.config import get_active_client_code, load_client_config, module_enabled
from services import auth_service
from services.guest_folios_models import AccessContext, AccessState
from services.guest_folios_ohip import FolioReader, FolioError, append_page, internal_id
from services.ohip_client import OhipClient
from services.ohip_config import load_ohip_config


def authorized_context(property_code, *, local_only=False, fresh=False):
    if local_only:
        # Reuse only the authenticated profile and permission decision already
        # checked by this workspace. Never refresh auth or query permissions.
        from datetime import datetime, timezone
        user = st.session_state.get("auth_user")
        checked = st.session_state.get("auth_checked_at", 0)
        if (not isinstance(user, auth_service.AuthenticatedUser)
                or not 0 <= datetime.now(timezone.utc).timestamp() - float(checked) < 300):
            raise FolioError("Diagnostic session unavailable.")
    else:
        user = auth_service.current_user()
        if fresh and user:
            user = auth_service._load_profile(user.id)
    entry = st.session_state.get("active_page", "guest_folios")
    code = get_active_client_code()
    config = load_client_config(code)
    permission_scope = (user.id, user.role, user.hotel_id, entry, code, property_code) if user else None
    if local_only:
        checked_scope, checked_at = st.session_state.get("folio_authorized_scope", (None, 0))
        if (permission_scope != checked_scope
                or not 0 <= datetime.now(timezone.utc).timestamp() - checked_at < 60):
            raise FolioError("Diagnostic session unavailable.")
    if (not user or user.status != "Active" or code != "sandy_lane" or property_code != "SANDYL"
        or user.hotel_id != "SANDYL" or entry not in ("guest_folios", "reports")
        or config.get("ohip", {}).get("hotel_id") != "SANDYL"
        or config.get("reports", {}).get("property_code") != "SANDYL"
        or not module_enabled("guest_folios", config) or not module_enabled(entry, config)
        or (not local_only and not auth_service.module_allowed(user.role, "guest_folios", user.hotel_id, **({"fresh": True} if fresh else {})))
        or (not local_only and not auth_service.module_allowed(user.role, entry, user.hotel_id, **({"fresh": True} if fresh else {})))):
        raise FolioError("Guest Folios access denied for this user/property.")
    if not local_only:
        from datetime import datetime, timezone
        st.session_state["folio_authorized_scope"] = (permission_scope, datetime.now(timezone.utc).timestamp())
    return config, AccessContext(user.id, user.hotel_id, AccessState.ALLOWED)


def make_reader(config, access):
    from services.folio_http import FolioSession
    session = FolioSession()
    try:
        return FolioReader(OhipClient(load_ohip_config(config), session=session, timeout=(5, 15)), access)
    except Exception:
        session.close()
        raise


def clear_state():
    old = st.session_state.pop("live_folio_reader", None)
    if old:
        try:
            old.client.clear_access_token()
        except Exception:
            pass
        try:
            old.client.session.close()
        except Exception:
            pass
    for key in ("live_folio_windows", "live_folio_reservation", "live_folio_error", "live_folio_selected", "csh_capture_result",
                "billing_snapshot", "billing_pdf", "billing_preview", "billing_diagnostic_pdf", "billing_diagnostic_preview",
                "billing_start", "billing_end", "billing_filter_alternative"):
        st.session_state.pop(key, None)


def can_export(window):
    return window.complete and not window.blocked and not window.confidential and bool(window.currency)


def amount_text(value):
    return "Not supplied" if value is None else format(value, "f") if isinstance(value, Decimal) else str(value)


def build_ohip_folio_pdf(window):
    if not can_export(window):
        raise FolioError("PDF unavailable: window is partial, restricted or currency is missing.")
    stream = BytesIO()
    styles = getSampleStyleSheet()
    document = SimpleDocTemplate(stream, pagesize=landscape(A4), leftMargin=24, rightMargin=24,
                                 topMargin=24, bottomMargin=24, title="Sandy Lane Guest Folio - OHIP read view")
    story = [Paragraph("Sandy Lane - Guest Folio", styles["Title"]),
             Paragraph(f"Window {window.number} | Currency {escape(window.currency)} | Current folio postings complete", styles["Normal"]),
             Paragraph("Read-only OHIP view; excludes folio history. Not a newly issued invoice. Missing amounts are not zero.", styles["Normal"]),
             Paragraph("Oracle window balance: " + amount_text(window.balance[0] if window.balance else None), styles["Normal"]), Spacer(1, 12)]
    columns = ["Folio", "Transaction", "Date", "Code", "Description", "Posted amount", "Debit", "Credit"]
    data = [columns]
    for row in window.rows:
        data.append([Paragraph(escape(amount_text(row.get(key))), styles["BodyText"]) for key in columns])
    table = Table(data, colWidths=[58, 70, 70, 46, 245, 85, 90, 90], repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0,0),(-1,0),colors.HexColor("#12213f")),
        ("TEXTCOLOR",(0,0),(-1,0),colors.white), ("VALIGN",(0,0),(-1,-1),"TOP"),
        ("GRID",(0,0),(-1,-1),0.25,colors.lightgrey), ("FONTSIZE",(0,0),(-1,-1),8)]))
    story.append(table)
    document.build(story)
    return stream.getvalue()


def show_windows(windows):
    st.caption("Current folios only; folio history excluded. Each window has independent pagination. Confidential windows are withheld.")
    st.table([{"Window": w.number, "Rows": len(w.rows), "Currency": w.currency or "Not supplied",
               "Status": "Restricted" if w.confidential else "Blocked" if w.blocked else "Complete" if w.complete else "Partial - more pages"} for w in windows])
    visible = [w for w in windows if not w.confidential]
    if not visible:
        st.info("No visible windows were returned. This does not establish absence of folios or remote permissions.")
        return
    number = st.selectbox("Folio window", [w.number for w in visible], key="live_folio_selected")
    window = next(w for w in visible if w.number == number)
    st.caption("Currency: " + (window.currency or "Not supplied") + "; Oracle window balance: " + amount_text(window.balance[0] if window.balance else None))
    st.dataframe(window.rows, hide_index=True)
    if not window.complete:
        st.warning("Partial window. PDF export is unavailable until all current postings are retrieved and validated.")
    if can_export(window):
        st.download_button("Download OHIP folio PDF", build_ohip_folio_pdf(window),
                           file_name="sandy_lane_guest_folio.pdf", mime="application/pdf")
    else:
        st.caption("PDF unavailable: incomplete/restricted window or currency missing.")
    return window


def render_capture(property_code):
    """Separate one-shot diagnostic; no reader, identity or raw payload retained."""
    st.caption("Case-A diagnostic: first page only (offset 0, limit 20). No continuation or PDF. Requires separate operational authorization before use.")
    capture_confirmation = st.text_input("Diagnostic confirmation", key="csh_capture_confirmation").strip()
    attempted = st.session_state.get("csh_capture_attempted", False)
    if st.button("Capture diagnostic first page (case-A)", disabled=attempted or not capture_confirmation) and not attempted:
        # Consume the session budget before authorization, resolution or transport.
        # clear_state deliberately cannot reset this budget.
        st.session_state["csh_capture_attempted"] = True
        reader = None
        result = {"status": "stopped", "http_status": "unknown"}
        try:
            config, access = authorized_context(property_code)
            reader = make_reader(config, access)
            rows = reader.search(confirmation=capture_confirmation)
            if len(rows) != 1:
                raise FolioError("Diagnostic resolution failed.")
            result["structure"] = reader.capture_first_page(internal_id(rows[0]))
            result["status"] = "observed_stop_no_continuation"
        except Exception:
            # Neither exception text nor remote payload/audit reaches the UI.
            result = {"status": "stopped", "http_status": "unknown"}
        finally:
            if reader is not None:
                statuses = [entry.get("http_status") for entry in reader.audit
                            if entry.get("stage") == "CSH"]
                if statuses and type(statuses[-1]) is int and 100 <= statuses[-1] <= 599:
                    result["http_status"] = statuses[-1]
                try:
                    reader.client.clear_access_token()
                except Exception:
                    pass
                try:
                    reader.client.session.close()
                except Exception:
                    pass
        st.session_state["csh_capture_result"] = result
    result = st.session_state.get("csh_capture_result")
    if result:
        st.write(result)
        st.caption("Stopped. Completeness unproven; second page and PDF unavailable.")


def render(property_code, property_name):
    st.subheader("Guest Folios")
    st.caption("Live OHIP reservation folios")
    if st.session_state.get("folio_history_preflight", False):
        # Handle this rerun before ordinary authorization/cleanup: a stale
        # local permission must neither refresh auth nor destroy a valid reader.
        from modules.reports.folio_diagnostic_preflight import render as render_preflight
        render_preflight(property_code)
        return
    try:
        config, access = authorized_context(property_code)
    except Exception:
        clear_state()
        st.error("Guest Folios access denied for this user/property.")
        return
    scope = (access.subject_id, access.hotel_id, get_active_client_code())
    if st.session_state.get("live_folio_scope") != scope:
        clear_state()
        st.session_state.live_folio_scope = scope
    st.caption("Sandy Lane | Enterprise ESANDY | Hotel SANDYL. Explicit read actions only; no database fallback or payment/posting operations.")
    from modules.reports.folio_diagnostic_preflight import render as render_preflight
    render_preflight(property_code)
    with st.form("live_folio_search"):
        reservation_id = st.text_input("Internal Reservation ID (optional)")
        confirmation = st.text_input("Confirmation (optional)")
        submitted = st.form_submit_button("Load reservation folios")
    if st.button("Clear live folios"):
        clear_state()
        st.rerun()
    if submitted:
        clear_state()
        reader = None
        try:
            if bool(reservation_id.strip()) == bool(confirmation.strip()):
                raise FolioError("Enter an internal Reservation ID or confirmation, exclusively.")
            reader = make_reader(config, access)
            st.session_state.live_folio_reader = reader
            rid = reservation_id.strip()
            if confirmation.strip():
                rows = reader.search(confirmation=confirmation.strip())
                if not rows:
                    st.info("No reservations matched the confirmation; no folio request was made.")
                    return
                rid = internal_id(rows[0])
            from services.guest_billing import BillingService
            from services.guest_folios_models import ReservationRef, ReservationSummary
            service = BillingService(reader)
            # Search above already validates unique reservation/hotel identity.
            if confirmation.strip():
                from services.guest_billing import parse_date, scalar
                stay = rows[0].get("roomStay", {})
                stay = stay if isinstance(stay, dict) else {}
                reservation = ReservationSummary(ReservationRef("SANDYL", rid, confirmation.strip()),
                    room=scalar(stay.get("roomId")), arrival=parse_date(stay.get("arrivalDate")),
                    departure=parse_date(stay.get("departureDate")))
            else:
                reservation = ReservationSummary(ReservationRef("SANDYL", rid))
            snapshot = service.load(reservation)
            windows = snapshot.windows
            st.session_state.billing_snapshot = snapshot
            st.session_state.live_folio_reservation = rid
            st.session_state.live_folio_windows = windows
        except FolioError as exc:
            st.session_state.live_folio_error = str(exc)
        except Exception:
            st.session_state.live_folio_error = "Live folios could not be loaded; private details withheld."
    render_capture(property_code)
    reader = st.session_state.get("live_folio_reader")
    if reader:
        st.table(reader.audit)
    if st.session_state.get("live_folio_error"):
        st.error(st.session_state.live_folio_error)
    snapshot = st.session_state.get("billing_snapshot")
    if snapshot is not None:
        render_billing_snapshot(snapshot, reader)


def render_billing_snapshot(snapshot, reader):
    from services.guest_billing import BillingService, Integrity, REASONS
    from services.billing_statement_pdf import build_billing_statement, statement_fingerprint, amount_text as money_text
    reservation = snapshot.reservation
    st.write({"Confirmation": reservation.reference.confirmation or "Not supplied",
              "Room": reservation.room or "Not supplied", "Arrival": str(reservation.arrival or "Not supplied"),
              "Departure": str(reservation.departure or "Not supplied")})
    if snapshot.error:
        st.error(snapshot.error)
    if not snapshot.windows:
        st.info("UNAVAILABLE - No billing windows were returned. This does not establish a zero balance.")
        return
    st.table([{"Window": w.number, "Transactions": len(w.transactions), "Integrity": w.status.value,
               "Source": w.source} for w in snapshot.windows])
    number = st.selectbox("Folio window", [w.number for w in snapshot.windows], key="live_folio_selected")
    window = next(w for w in snapshot.windows if w.number == number)
    st.caption("Choose a verified period of at most 30 days. The statement describes retrieved current billing data; it does not reproduce a historical invoice.")
    start = st.date_input("Billing period start", value=reservation.arrival, key="billing_start")
    end = st.date_input("Billing period end", value=reservation.departure, key="billing_end")
    valid_period = start is not None and end is not None and 0 <= (end-start).days < 30
    if not valid_period:
        st.info("Enter a start and end date within 30 days before requesting a complete statement. You can inspect the current response below.")
    primary = st.button("Retrieve window transactions", disabled=not valid_period or window.confidential)
    filter_alternative = st.checkbox("Apply date range to transaction alternative", value=False, key="billing_filter_alternative")
    alternative = st.button("Retrieve transaction alternative", disabled=window.confidential or (filter_alternative and not valid_period))
    st.caption("The alternative includes billed transactions and generated tax transactions. A diagnostic copy can show retrieved rows; the final statement requires COMPLETE.")
    if primary or alternative:
        st.session_state.pop("billing_pdf", None)
        st.session_state.pop("billing_preview", None)
        st.session_state.pop("billing_diagnostic_pdf", None)
        st.session_state.pop("billing_diagnostic_preview", None)
        result = BillingService(reader).retrieve(reservation.reference.reservation_id, number,
                   period=(start,end) if valid_period and (primary or filter_alternative) else None, alternative=alternative)
        # If a read fails, keep prior inspected rows but invalidate the snapshot.
        if result.status is Integrity.UNAVAILABLE and window.transactions:
            window.issue("transport")
            window.terminal = False
            window.validate()
        else:
            snapshot.windows[snapshot.windows.index(window)] = result
        st.rerun()
    window.validate()
    st.subheader("Data integrity: " + window.status.value)
    st.caption("Retrieved scope: " + (f"{window.period[0]} to {window.period[1]}" if window.period else "No explicit date filter; full historical coverage is unproven."))
    for issue in window.issues:
        st.warning(REASONS[issue])
    if window.confidential:
        for key in ("billing_diagnostic_pdf", "billing_diagnostic_preview", "billing_pdf", "billing_preview"):
            st.session_state.pop(key, None)
        return
    def currency(m):
        return m.currency if m else "Not supplied"
    st.dataframe([{"Transaction": t.transaction_id, "Date": t.business_date, "Posting date": t.posting_date,
        "Code": t.code, "Description": t.description, "Type": t.transaction_type,
        "Charge / debit": money_text(t.debit), "Debit currency": currency(t.debit),
        "Credit / payment": money_text(t.credit), "Credit currency": currency(t.credit),
        "Original posted amount": money_text(t.posted), "Original currency": currency(t.posted),
        "Signed source amount": str(t.signed_amount) if t.signed_amount is not None else "Not supplied"}
        for t in window.transactions], hide_index=True, use_container_width=True)
    st.caption("Totals below sum supplied ledger amounts only. Missing sides remain unknown; original payment currency is never converted or added to ledger currency.")
    totals = {"Observed charges / debits": window.debits, "Observed credits / payments": window.credits,
              "Observed net": window.net, "OPERA balance": window.balance, **window.reported_totals}
    st.table([{"Measure": k, "Amount": money_text(v), "Currency": currency(v)} for k,v in totals.items()])
    render_diagnostic_pdf(reservation, window)
    if window.status is not Integrity.COMPLETE:
        st.session_state.pop("billing_pdf", None)
        st.session_state.pop("billing_preview", None)
        st.info("The final PDF is unavailable until this window is COMPLETE. A diagnostic copy does not certify completeness.")
        st.button("Preview Final PDF", disabled=True)
        st.button("Download Final PDF", disabled=True)
        return
    fingerprint = statement_fingerprint(reservation, window)
    cache = st.session_state.get("billing_pdf")
    if cache is None or cache[0] != fingerprint:
        try:
            cache = (fingerprint, build_billing_statement(reservation, window))
            st.session_state.billing_pdf = cache
        except Exception:
            st.error("The validated statement could not be rendered. Contact support; no PDF was released.")
            return
    if st.button("Preview Final PDF"):
        st.session_state.billing_preview = fingerprint
    st.download_button("Download Final PDF", cache[1],
                       file_name="sandy_lane_billing_statement.pdf", mime="application/pdf")
    if st.session_state.get("billing_preview") == fingerprint:
        from streamlit_pdf_viewer import pdf_viewer
        pdf_viewer(cache[1], height=700)


def render_diagnostic_pdf(reservation, window):
    from services.billing_statement_pdf import build_diagnostic_statement, statement_fingerprint
    fingerprint = statement_fingerprint(reservation, window)
    cache = st.session_state.get("billing_diagnostic_pdf")
    if cache is not None and cache[0] != fingerprint:
        st.session_state.pop("billing_diagnostic_pdf", None)
        st.session_state.pop("billing_diagnostic_preview", None)
        cache = None
    available = bool(window.transactions) and not window.confidential
    st.caption("Diagnostic PDF: retrieved transactions and observed totals only. Every page is marked INCOMPLETE DATA / NOT AN OFFICIAL INVOICE.")
    if st.button("Generate Diagnostic PDF", disabled=not available):
        try:
            cache = (fingerprint, build_diagnostic_statement(reservation, window))
            st.session_state.billing_diagnostic_pdf = cache
            st.session_state.pop("billing_diagnostic_preview", None)
        except Exception:
            st.session_state.pop("billing_diagnostic_pdf", None)
            st.session_state.pop("billing_diagnostic_preview", None)
            cache = None
            st.error("The diagnostic document could not be rendered. No PDF was released; contact support.")
    if st.button("Preview Diagnostic PDF", disabled=cache is None or not available):
        st.session_state.billing_diagnostic_preview = fingerprint
    if cache is None or not available:
        st.button("Download Diagnostic PDF", disabled=True)
        return
    st.download_button("Download Diagnostic PDF", cache[1], file_name="sandy_lane_diagnostic_billing.pdf", mime="application/pdf")
    if st.session_state.get("billing_diagnostic_preview") == fingerprint:
        from streamlit_pdf_viewer import pdf_viewer
        pdf_viewer(cache[1], height=700)
