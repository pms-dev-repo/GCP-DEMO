"""Saved Folio Search / Workspace. Normal UI never constructs OHIP or writes."""
from decimal import Decimal
from httpx import TimeoutException
import streamlit as st

from services.guest_folio_sync import SyncFailure, synchronize  # Backward-compatible worker imports; never called by render.


def money_text(value):
    return None if value is None else str(value["amount"]) + " " + value["currency"]


def transaction_rows(transactions):
    """Explicit display projection; never expose raw payloads or internal identity."""
    return [{"Transaction": t.get("transaction_id"), "Business date": t.get("business_date"),
             "Posting date": t.get("posting_date"), "Code": t.get("code"),
             "Description": t.get("description"), "Debit": money_text(t.get("debit")),
             "Credit": money_text(t.get("credit")), "Posted amount": money_text(t.get("posted"))}
            for t in transactions]


def observed_totals(transactions):
    result = {}
    for side in ("debit", "credit"):
        amounts = [t[side] for t in transactions if t.get(side) is not None]
        currencies = {m["currency"] for m in amounts}
        if len(currencies) == 1:
            result[side] = {"amount": format(sum((Decimal(m["amount"]) for m in amounts), Decimal(0)), "f"),
                            "currency": amounts[0]["currency"]}
    if len(result) == 2 and result["debit"]["currency"] == result["credit"]["currency"]:
        result["net"] = {"amount": format(Decimal(result["debit"]["amount"]) - Decimal(result["credit"]["amount"]), "f"),
                         "currency": result["debit"]["currency"]}
    return {k: money_text(v) for k, v in result.items()}


def render(property_code):
    st.subheader("Guest Folios")
    section = st.radio("Guest Folios view", ["Issued Folios", "Folio Delivery Tracking"], horizontal=True)
    if section == "Folio Delivery Tracking":
        st.session_state.pop("gf_issued_results", None)
        st.session_state.pop("gf_issued_pdf", None)
        clear_search()
        render_delivery_tracking(property_code)
    else:
        render_issued_folios(property_code)


def render_saved_folio_workspace(property_code):
    """Saved billing workspace retained for internal use."""
    from modules.reports.ohip_folios import authorized_context
    from services.database import get_supabase
    from services.guest_folio_store import SupabaseFolioRepository
    from services.guest_folio_workspace import (reservation_results, reservation_info,
        window_versions, display_money, FOLIO_TYPES, DETAILED, saved_folio_number, saved_folio_label)
    from services.stored_folio_statement import selected_statement

    st.caption("Search reservations, review the account and generate a folio from saved billing data.")
    search_text = st.text_input("Search reservations", placeholder="Search by confirmation, folio, last name or room...",
                                key="gf_explicit_confirmation", on_change=clear_search).strip()
    submitted = st.button("Search", key="gf_search_submit", type="primary")
    with st.expander("Departure Date"):
        from datetime import date
        departure_value = st.date_input("Departure Date", value=date.today(),
                                        key="gf_explicit_departure", on_change=clear_search)
        date_submitted = st.button("Search departure date", key="gf_departure_submit")
    previous = st.session_state.get("gf_search_result")
    use_date = date_submitted or (not submitted and previous is not None and previous[0][1] == "Departure Date")
    criterion = "Departure Date" if use_date else "Universal"
    departure = departure_value if use_date else None
    submitted = submitted or date_submitted
    query = (property_code, criterion, search_text, departure)
    cached = st.session_state.get("gf_search_result")
    if cached is not None and cached[0] != query:
        clear_search()
        cached = None
    prompt = "Enter a confirmation, folio, last name or room and press Search."
    if not use_date and not search_text:
        clear_search()
        st.info(prompt)
        return
    if not submitted and cached is None:
        st.info(prompt)
        return
    try:
        _, access = authorized_context(property_code)
        repository = SupabaseFolioRepository(get_supabase(), access)
        if cached is not None and cached[1] != (access.subject_id, access.hotel_id):
            clear_search()
            cached = None
            if not submitted:
                st.info(prompt)
                return
        if submitted:
            clear_search()
            with st.spinner("Searching saved reservations..."):
                history = None
                results = (repository.search(access.hotel_id, departure=departure) if use_date else
                           repository.universal_search(access.hotel_id, search_text))
            st.session_state["gf_search_result"] = (query, (access.subject_id, access.hotel_id), results, history)
        else:
            _, _, results, history = cached
    except ValueError as exc:
        clear_search()
        st.info(str(exc))
        return
    except (TimeoutError, TimeoutException):
        clear_search()
        st.error("Saved reservations could not be loaded within the connection time limit. Check access or connection and press Search to retry.")
        return
    except Exception:
        clear_search()
        st.error("Saved reservations could not be loaded. Check access or connection and press Search to retry.")
        return
    if not results:
        clear_statement()
        st.info("No saved reservations found for this departure date." if departure is not None else
                "No saved reservations found for this confirmation number. Only externally updated billing data is available."
                if criterion == "Confirmation Number" else
                "No saved reservations found for this search. Only externally updated billing data is available.")
        return
    rows = []
    for saved in results:
        info = reservation_info(saved)
        rows.append({"Confirmation": info["Confirmation"], "Guest Name": info["Guest"],
                     "Room": info["Room"], "Arrival": info["Arrival"],
                     "Departure": info["Departure"], "Status": info["Reservation Status"]})
    selection = st.dataframe(rows, hide_index=True, width="stretch",
        selection_mode="single-row", on_select=clear_reservation,
        key=f"gf_results_{st.session_state.get('gf_search_generation', 0)}")
    selected_rows = selection.selection.rows
    selected_index = selected_rows[0] if len(selected_rows) == 1 else None
    count, action = st.columns([3, 1])
    count.caption(f"{len(results)} reservations found")
    if action.button("Select Reservation", disabled=selected_index is None,
                     key="gf_select_reservation", type="primary"):
        clear_reservation()
        st.session_state["gf_confirmed_reservation"] = results[selected_index]["reservation_id"]
    by_reservation = {s["reservation_id"]: s for s in results}
    reservation_key = st.session_state.get("gf_confirmed_reservation")
    if reservation_key not in by_reservation:
        st.caption("Select a row, then press Select Reservation to load its saved windows.")
        return
    current = by_reservation[reservation_key]
    try:
        if history is None:
            history_key = (access.subject_id, access.hotel_id, current['confirmation'])
            stored_history = st.session_state.get('gf_window_history')
            if stored_history is None or stored_history[0] != history_key:
                history = repository.history(access.hotel_id, current["confirmation"], metadata=True)
                st.session_state['gf_window_history'] = (history_key, history)
            else:
                history = stored_history[1]
        # The discovery index deliberately omits balances. Once selected, use
        # the existing metadata history for the reservation/account display.
        current = next((r for r in reservation_results(history, access.hotel_id,
            confirmation=current['confirmation']) if r['reservation_id'] == reservation_key), current)
        info = reservation_info(current)
        st.markdown("**Reservation Status: " + info["Reservation Status"].replace("*", "") + "**")
        st.metric("Account Balance (OPERA)", info["Account Balance (OPERA)"])
        st.caption("OPERA-provided reservation balance recorded with the saved reservation; not calculated from the listed transactions.")
        columns = st.columns(4)
        for column, label in zip(columns, ("Guest", "Room", "Arrival", "Departure")):
            column.metric(label, info[label] or "Not available")
        st.caption("Confirmation: " + info["Confirmation"] + " | Currency: " + info["Currency"])
        versions = window_versions(history, access.hotel_id, reservation_key,
            confirmation=current["confirmation"])
        if not versions:
            clear_statement()
            st.info("No saved billing windows are available for this reservation.")
            return
        # List metadata only; validate financial evidence after window selection.
        window_table = []
        try:
            delivery_rows = delivery_repository(access).history(reservation_id=reservation_key)
        except Exception:
            delivery_rows = None
        from services.guest_folio_delivery import delivery_status
        for number, saved in versions.items():
            snapshot = saved[0]
            window_table.append({"Folio Number": saved_folio_number(snapshot), "Billing Window": number,
                "Saved at": snapshot['saved_at'], "Integrity": snapshot['batch']['window']['status'],
                "Delivery Status": delivery_status(None if delivery_rows is None else [a for a in delivery_rows
                    if a['snapshot_key'] == snapshot['idempotency_key'] and a['window_number'] == number])})
        st.write("Reservation Folios / Windows")
        selection = st.dataframe(window_table, hide_index=True, width="stretch",
            selection_mode="single-row", on_select=clear_folio,
            key=f"gf_folios_{st.session_state.get('gf_folio_generation', 0)}")
        selected_rows = selection.selection.rows
        selected_index = selected_rows[0] if len(selected_rows) == 1 else None
        if st.button("Select Folio", disabled=selected_index is None,
                     key="gf_select_folio", type="primary"):
            clear_folio()
            st.session_state["gf_confirmed_folio"] = list(versions)[selected_index]
        st.caption("All available saved windows are listed. Other windows or newer postings may not have been captured. Window balances require an explicit OPERA amount and currency.")
        number = st.session_state.get("gf_confirmed_folio")
        if number not in versions:
            st.caption("Select a row, then press Select Folio to load account details.")
            return
        snapshot = versions[number][0]
        if len(versions[number]) > 1:
            with st.expander("Earlier statements"):
                saved = versions[number]
                labels = {s["idempotency_key"]: saved_folio_label(s) + " | " + str(s["saved_at"]) for s in saved}
                key = st.selectbox("Statement date", list(labels), format_func=labels.get,
                    key=f"gf_history_{access.subject_id}_{reservation_key}_{number}")
            if key != snapshot["idempotency_key"]:
                snapshot = next(s for s in saved if s["idempotency_key"] == key)
        detail_key = (access.subject_id, access.hotel_id, snapshot['idempotency_key'])
        selected = st.session_state.get('gf_selected_detail')
        if selected is None or selected[0] != detail_key:
            with st.spinner('Loading selected billing window...'):
                if snapshot.get('_metadata'):
                    snapshot = repository.snapshot(access.hotel_id, snapshot)
                detail = repository.details(access.hotel_id, snapshot)
                model = selected_statement(snapshot, detail, number, access)
                st.session_state['gf_selected_detail'] = (detail_key, snapshot, detail, model)
        else:
            _, snapshot, detail, model = selected
        st.subheader(saved_folio_label(snapshot))
        st.text("Bill to: " + (model.bill_to_name or model.reservation.guest_name or "Not available"))
        st.caption("Selected folio reservation status: " + reservation_info(snapshot)["Reservation Status"])
        totals = st.columns(3)
        for column, label, value in zip(totals,
                ("Total Charges", "Total Credits", "Observed Net (not a balance)"),
                (model.window.debits, model.window.credits, model.window.net)):
            column.metric(label, display_money(value))
        if model.window.status.value != "COMPLETE":
            st.warning("Billing data is " + model.window.status.value +
                ". Observed totals do not establish a final balance. Missing amounts are not zero.")
        rows = [{"Date": t.business_date or t.posting_date, "Description": t.description,
                 "Charges": display_money(t.charge_amount) if t.charge_amount is not None else None,
                 "Credits": display_money(t.credit_amount) if t.credit_amount is not None else None}
                for t in model.window.transactions]
        st.dataframe(rows, hide_index=True, width="stretch")
        folio_type = st.selectbox("Folio Type", FOLIO_TYPES, key="gf_folio_type")
        from services.folio_arrangements import arrangement_unavailable_reason
        reason = arrangement_unavailable_reason(model) if folio_type != DETAILED else None
        if reason is not None:
            clear_statement()
            st.info(reason)
            st.button("Generate Folio", disabled=True, key="gf_generate_unavailable")
            return
        render_statement(snapshot, detail, number, access, folio_type=folio_type)
    except Exception:
        clear_statement()
        st.error("Saved account details could not be loaded. Retry the search or contact support.")


def clear_search():
    """Invalidate submitted results and generated documents whenever search inputs change."""
    st.session_state.pop("gf_search_result", None)
    st.session_state["gf_search_generation"] = st.session_state.get("gf_search_generation", 0) + 1
    clear_reservation()


def clear_reservation():
    """Row selection alone must never load reservation data."""
    st.session_state.pop("gf_confirmed_reservation", None)
    st.session_state.pop('gf_window_history', None)
    st.session_state["gf_folio_generation"] = st.session_state.get("gf_folio_generation", 0) + 1
    clear_folio()


def clear_folio():
    """Clear the confirmed window without hydrating the newly highlighted row."""
    st.session_state.pop("gf_confirmed_folio", None)
    st.session_state.pop('gf_selected_detail', None)
    clear_statement()


def clear_statement():
    for key in ("gf_statement_pdf", "gf_statement_preview", "gf_email_open", "gf_recipient", "gf_subject", "gf_email_prepared", "gf_email_refreshed", "gf_email_delivery", "gf_email_contact_source"):
        st.session_state.pop(key, None)


def render_statement(snapshot, detail, number, access, *, folio_type="Detailed Folio (1)"):
    from services.stored_folio_statement import selected_statement
    from services.billing_statement_pdf import build_stored_statement
    from services.guest_folio_workspace import DETAILED, status_label
    try:
        model = selected_statement(snapshot, detail, number, access)
        from services.guest_folio_workspace import require_folio_type, ARRANGEMENT
        require_folio_type(folio_type, model)
        if folio_type == ARRANGEMENT:
            from services.folio_arrangements import arrangement_statement
            model = arrangement_statement(model)
        # Context includes renderer/type and the exact selected window/version/user.
        cache_key = model.fingerprint + "|" + folio_type + "|guest-design-v1"
        cache = st.session_state.get("gf_statement_pdf")
        if cache is not None and cache[0] != cache_key:
            clear_statement()
            cache = None
        st.caption(model.title + " | " + status_label(model.reservation_status))
        if model.window.status.value == "INCONSISTENT":
            clear_statement()
            st.error("This window has inconsistent billing data. A guest folio cannot be released; contact support.")
            return
        from services.guest_folio_delivery import delivery_status
        try:
            tracking = delivery_repository(access).history(snapshot_key=snapshot['idempotency_key'],
                window_number=number, folio_type=4 if folio_type == ARRANGEMENT else 1,
                renderer_context=cache_key, **({'attachment_sha256': __import__('hashlib').sha256(cache[1]).hexdigest()} if cache is not None else {}))
        except Exception:
            tracking = None
        st.caption("Delivery Status: " + delivery_status(tracking) + " | Sent means SMTP acceptance only.")
        if st.button("Generate Folio", key="gf_generate_folio"):
            cache = (cache_key, build_stored_statement(model))
            st.session_state["gf_statement_pdf"] = cache
        if cache is not None:
            from streamlit_pdf_viewer import pdf_viewer
            from services.guest_folio_email import recipient_contact, folio_subject, refresh_guest_email, prepare_email, delivery_available, email_identity, send_confirmed
            from services.guest_folio_workspace import saved_folio_number
            filename = ("sandy_lane_arrangement_summary.pdf" if folio_type == ARRANGEMENT else "sandy_lane_detailed_folio.pdf")
            pdf_viewer(cache[1], height=700, key="gf_pdf_viewer")
            st.download_button("Download Folio", cache[1], file_name=filename,
                               mime="application/pdf", key="gf_statement_download")
            if st.button("Prepare Email", key="gf_email_start"):
                st.session_state['gf_email_open'] = True
            if st.session_state.get('gf_email_open'):
                profile_id, stored_email = recipient_contact(snapshot)
                contact_source = (profile_id, stored_email)
                if st.session_state.get('gf_email_contact_source') != contact_source:
                    st.session_state.pop('gf_recipient', None)
                    st.session_state.pop('gf_email_delivery', None)
                    st.session_state['gf_email_contact_source'] = contact_source
                if 'gf_recipient' not in st.session_state:
                    st.session_state['gf_recipient'] = stored_email or ''
                st.caption("Guest: " + (model.reservation.guest_name or "Not available") +
                    " | Confirmation: " + snapshot['confirmation'] + " | Folio: " + saved_folio_number(snapshot) +
                    " | Folio Type: " + folio_type + " | Window: " + str(number) + " | Payee: " + (model.bill_to_name or "Not available"))
                st.caption("Recipient Profile: " + (model.bill_to_name or model.reservation.guest_name or "Not available") +
                    (" (Payee)." if model.bill_to_name else " (Reservation Guest).") +
                    " Refresh reads this profile only; you may enter another valid Recipient Email.")
                if st.button("Refresh Email from OPERA", disabled=not profile_id, key="gf_email_refresh"):
                    st.session_state.pop('gf_email_delivery', None)
                    reader = None
                    try:
                        from modules.reports.ohip_folios import authorized_context, make_reader
                        config, live_access = authorized_context(access.hotel_id, fresh=True)
                        if live_access != access:
                            raise ValueError("Access changed.")
                        reader = make_reader(config, live_access)
                        st.session_state['gf_recipient'] = refresh_guest_email(reader, profile_id) or ''
                        st.session_state.pop('gf_email_prepared', None)
                        st.session_state['gf_email_refreshed'] = True
                        st.success("Recipient contact refreshed from OPERA.")
                    except Exception:
                        st.error("Recipient email could not be refreshed. Retry; Preview and Download remain available.")
                    finally:
                        if reader is not None:
                            reader.client.clear_access_token()
                            reader.client.session.close()
                if not profile_id:
                    st.caption("Recipient Profile ID unavailable in this saved window; refresh unavailable.")
                from services.guest_folio_email import valid_email
                if not valid_email(st.session_state['gf_recipient']):
                    st.warning("Missing Email \u2014 Update the Recipient Profile in OPERA Cloud, then refresh.")
                st.text_input("Recipient Email", key="gf_recipient")
                if 'gf_subject' not in st.session_state:
                    st.session_state['gf_subject'] = folio_subject(snapshot['confirmation'])
                st.text_input("Subject", key="gf_subject")
                st.caption("Attachment: " + filename + " | " + folio_type)
                available = delivery_available()
                if not available:
                    st.warning("Sending unavailable: the existing mail transport is disabled or unavailable. No email has been sent.")
                try:
                    identity = email_identity((cache_key, profile_id), st.session_state['gf_recipient'],
                                              st.session_state['gf_subject'], cache[1], filename)
                except ValueError:
                    identity = None
                delivery = st.session_state.setdefault('gf_email_delivery', {})
                if delivery.get('identity') != identity:
                    delivery.clear()
                    delivery['identity'] = identity
                if st.button("Prepare for Final Confirmation", key="gf_email_prepare", disabled=identity is None):
                    delivery.clear()
                    import uuid
                    delivery.update(identity=identity, confirmed=identity, claim_id=str(uuid.uuid4()))
                if delivery.get('confirmed') == identity and identity is not None:
                    st.info("Final confirmation - To: " + st.session_state['gf_recipient'] +
                            " | Subject: " + st.session_state['gf_subject'] +
                            " | Attachment: " + filename + " | " + folio_type)
                    if st.button("Send Email Now", key="gf_email_send", disabled=not available or delivery.get('attempted', False)):
                        from services.guest_folio_delivery import send_tracked
                        import hashlib
                        delivery['attempted'] = True
                        delivery.pop('confirmed', None)
                        payload = dict(id=delivery['claim_id'], hotel_id=access.hotel_id,
                            actor=access.subject_id, reservation_id=snapshot['reservation_id'],
                            snapshot_key=snapshot['idempotency_key'], confirmation=snapshot['confirmation'],
                            window_number=number, folio_number=saved_folio_number(snapshot),
                            folio_type=4 if folio_type == ARRANGEMENT else 1,
                            renderer_context=cache_key,
                            attachment_sha256=hashlib.sha256(cache[1]).hexdigest(),
                            recipient=st.session_state['gf_recipient'])
                        with st.status("Preparing delivery", expanded=True) as feedback:
                            try:
                                delivery['status'] = send_tracked(delivery_repository(access), payload,
                                    st.session_state['gf_recipient'], st.session_state['gf_subject'],
                                    cache[1], filename, progress=feedback.write)
                            except Exception:
                                delivery['status'] = "Status unavailable: no SMTP submission; claim may be reserved. Do not repeat."
                            feedback.update(label=delivery['status'], state="complete" if delivery['status'].startswith('Sent:') else "error")
                        st.rerun()
                if delivery.get('status'):
                    st.info(delivery['status'])

    except Exception:
        clear_statement()
        st.error("The selected folio could not be generated. No document was released; retry or contact support.")


def _issued_amount(value):
    if value is None:
        return "—"
    amount = Decimal(str(value))
    return f"-${abs(amount):,.2f}" if amount < 0 else f"${amount:,.2f}"


def _build_issued_pdf(row, access, config):
    from services.issued_folio_pdf import build_issued_folio_pdf, payment_cards, payment_cashiers
    from modules.reports.ohip_folios import make_reader
    from services.database import get_supabase
    from services.guest_folio_store import SupabaseFolioRepository
    from services.guest_folio_workspace import saved_folio_number
    from services.guest_folios_ohip import FolioError
    from services.stored_folio_statement import selected_statement

    store = SupabaseFolioRepository(get_supabase(), access)
    number, window = row["Folio"], row["Window"]
    reservations = {
        (item["reservation_id"], item["confirmation"])
        for item in store.search(access.hotel_id, folio=number)
    }
    if len(reservations) != 1:
        raise FolioError("No unique saved billing detail matches this folio.")
    reservation_id, confirmation = reservations.pop()
    matches = [
        item for item in store.history(access.hotel_id, confirmation, metadata=True)
        if item["reservation_id"] == reservation_id
        and item["batch"]["window_number"] == window
        and item["batch"]["window"]["status"] == "COMPLETE"
        and saved_folio_number(item) == number
    ]
    if not matches:
        raise FolioError("Complete saved billing detail is unavailable for this exact folio and window.")
    snapshot = store.snapshot(access.hotel_id, matches[0])
    if saved_folio_number(snapshot) != number or (
        row.get("Confirmation number") and str(row["Confirmation number"]) != str(snapshot["confirmation"])
    ):
        raise FolioError("Saved billing detail does not match the selected folio.")
    statement = selected_statement(snapshot, store.details(access.hotel_id, snapshot), window, access)
    cashiers = payment_cashiers(snapshot["batch"].get("pages", []), reservation_id, number, statement.window)
    cards = {}
    if any((trx.transaction_type or "").casefold() == "payment" for trx in statement.window.transactions):
        reader = make_reader(config, access)
        try:
            cards = payment_cards(reader, number, statement.window)
        finally:
            reader.client.session.close()
    data = build_issued_folio_pdf(
        row, statement.reservation, statement.window, bill_to=statement.bill_to_name,
        cards=cards, cashiers=cashiers,
    )
    from services.guest_folio_email import recipient_contact

    profile_id, email = recipient_contact(snapshot)
    return data, {
        "snapshot_key": snapshot["idempotency_key"],
        "reservation_id": reservation_id,
        "confirmation": confirmation,
        "profile_id": profile_id,
        "email": email,
    }


def _build_live_issued_pdf(row, reader):
    from services.issued_folio_pdf import build_issued_folio_pdf, has_issued_posting_detail, payment_cards, payment_cashiers
    from services.guest_billing import BillingService, Integrity, parse_date
    from services.guest_folios_models import ReservationRef, ReservationSummary
    from services.guest_folios_ohip import FolioError, identifier, internal_id
    from urllib.parse import quote

    number, issued, window_number = row["Folio"], row["Issue date"], row["Window"]
    payload = reader.get("/csh/v1/hotels/SANDYL/folioHistory", {
        "folioDate": issued, "folioEndDate": issued, "folioNo": number, "limit": 50,
    })
    matches = [
        item for item in payload.get("folioHistory", [])
        if str(item.get("folioNo")) == number and item.get("start", "")[:10] == issued
        and item.get("folioWindowNo") == window_number
        and not item.get("confidential") and not item.get("anonymizedFolio")
    ]
    if len(matches) != 1 or payload.get("hasMore") or payload.get("warnings"):
        raise FolioError("OPERA could not confirm a unique match for this issued folio.")
    item = matches[0]
    reservation = item.get("reservationInfo") or {}
    reservation_id = reservation.get("reservationId")
    if isinstance(reservation_id, dict):
        reservation_id = reservation_id.get("id")
    reservation_id = identifier(str(reservation_id) if type(reservation_id) is int else reservation_id)
    from services.guest_folio_store import CaptureReader
    capture = CaptureReader(reader)
    window = BillingService(capture).retrieve(reservation_id, window_number, alternative=True)
    if {str(t.folio_id) for t in window.transactions} != {number}:
        raise FolioError("OPERA did not return transactions exclusively for this folio.")
    if window.status not in (Integrity.COMPLETE, Integrity.PARTIAL):
        raise FolioError("OPERA could not validate the billing detail for this folio.")
    diagnostic = window.status is Integrity.PARTIAL and not has_issued_posting_detail(window)
    detail = reader.get(
        f"/csh/v1/hotels/SANDYL/reservations/{quote(reservation_id, safe='')}/folios",
        {"summaryOnly": "true", "folioWindowNo": window_number, "includeFolioHistory": "true"},
    )
    billing = detail.get("reservationFolioInformation") or {}
    info = billing.get("reservationInfo") or {}
    if info.get("hotelId") != reader.access.hotel_id or internal_id(info) != reservation_id:
        raise FolioError("OPERA did not confirm the reservation shown on this folio.")
    stay = info.get("roomStay") or {}
    guest = info.get("reservationGuest") or {}
    payee = (item.get("payeeInfo") or {}).get("payeeName")
    if guest.get("guestRestricted") is not False or guest.get("anonymization"):
        payee = None
    summary = ReservationSummary(
        ReservationRef(reader.access.hotel_id, reservation_id),
        room=str(reservation["room"]) if reservation.get("room") else None,
        arrival=parse_date(stay.get("arrivalDate")),
        departure=parse_date(stay.get("departureDate")),
    )
    cashier = item.get("cashierNo")
    if not isinstance(cashier, (str, int)) or not str(cashier).isdigit():
        cashier = None
    return build_issued_folio_pdf(
        row, summary, window, bill_to=payee, diagnostic=diagnostic,
        cashier=cashier, cards=payment_cards(reader, number, window),
        cashiers=payment_cashiers(capture.pages, reservation_id, number, window),
    ), diagnostic, reservation_id if not diagnostic else None


def _save_issued_billing_record(row, access, config, reservation_id):
    from modules.reports.ohip_folios import make_reader
    from services.database import get_supabase
    from services.guest_folio_email import recipient_contact
    from services.guest_folio_store import SupabaseFolioRepository
    from services.guest_folio_sync import prepare_arrangement_reservation_windows
    from services.issued_folio_pdf import has_issued_posting_detail
    from services.guest_folio_workspace import saved_folio_number
    from services.guest_folios_ohip import FolioError, identifier

    confirmation = identifier(str(row["Confirmation number"]))
    reader = make_reader(config, access)
    try:
        batches = prepare_arrangement_reservation_windows(
            reader, confirmation, window_number=row["Window"],
        )
    finally:
        reader.client.session.close()
    if len(batches) != 1:
        raise FolioError("Billing record could not be matched.")
    batch = batches[0]
    window = batch["window"]
    if (
        batch["hotel_id"] != access.hotel_id
        or batch["reservation_id"] != reservation_id
        or batch["confirmation"] != confirmation
        or batch["window_number"] != row["Window"]
        or (window["status"] != "COMPLETE" and not has_issued_posting_detail(window))
        or window["confidential"] is not False
        or saved_folio_number({"batch": batch}) != row["Folio"]
    ):
        raise FolioError("Billing record could not be matched.")
    profile_id, email = recipient_contact({"batch": batch})
    SupabaseFolioRepository(get_supabase(), access, writes_enabled=True).save(batch)
    return {
        "snapshot_key": batch["idempotency_key"], "reservation_id": reservation_id,
        "confirmation": confirmation, "profile_id": profile_id, "email": email,
    }


def render_issued_folios(property_code):
    from datetime import datetime
    from uuid import uuid4
    from zoneinfo import ZoneInfo

    from modules.reports.ohip_folios import authorized_context, make_reader
    from services.database import get_supabase
    from services.guest_folios_ohip import FolioError
    from services.issued_folios import load_saved_issued_folios

    st.markdown("### Issued Folios")
    today = datetime.now(ZoneInfo("America/Barbados")).date()
    with st.form("gf_issued_filters"):
        start_col, end_col, number_col = st.columns([1, 1, 1.3])
        start = start_col.date_input("Issued from", value=today, format="DD/MM/YYYY")
        end = end_col.date_input("Issued through", value=today, format="DD/MM/YYYY")
        folio = number_col.text_input("Folio number", placeholder="All folios").strip()
        submitted = st.form_submit_button("Search", type="primary")
    try:
        _, access = authorized_context(property_code, fresh=submitted)
    except Exception:
        st.session_state.pop("gf_issued_results", None)
        st.session_state.pop("gf_issued_pdf", None)
        st.error("Issued folios are unavailable for this user or property.")
        return
    identity = (access.subject_id, access.hotel_id, start, end, folio)
    if submitted:
        st.session_state.pop("gf_issued_results", None)
        st.session_state.pop("gf_issued_pdf", None)
        if not 0 <= (end - start).days < 7:
            st.warning("Select up to seven consecutive issue dates.")
            return
        try:
            with st.spinner("Searching issued folios…"):
                rows = load_saved_issued_folios(get_supabase(), access.hotel_id, start, end)
        except Exception:
            st.error("Issued folios could not be loaded from Supabase.")
            return
        st.session_state["gf_issued_results"] = (
            identity, [row for row in rows if not folio or row["Folio"] == folio], uuid4().hex,
        )
    cached = st.session_state.get("gf_issued_results")
    if not cached or cached[0] != identity:
        st.session_state.pop("gf_issued_results", None)
        st.session_state.pop("gf_issued_pdf", None)
        return
    _, rows, search_id = cached
    if not rows:
        st.info("No issued folios matched your search.")
        return

    st.caption(f"{len(rows)} issued folios")
    selection = st.dataframe(
        [{"Issue date": row["Issue date"], "Folio number": row["Folio"],
          "Room": row.get("Room"), "Confirmation number": row.get("Confirmation number"),
          "Window": row["Window"], "Folio amount": _issued_amount(row["Amount"])} for row in rows],
        hide_index=True, width="stretch", selection_mode="single-row", on_select="rerun",
        key=f"gf_issued_table_{search_id}",
    )
    indices = selection.selection.rows
    index = indices[0] if len(indices) == 1 and 0 <= indices[0] < len(rows) else None
    pdf_key = (identity, search_id, index)
    pdf = st.session_state.get("gf_issued_pdf")
    if pdf and (len(pdf) != 5 or pdf[0] != pdf_key):
        st.session_state.pop("gf_issued_pdf", None)
        pdf = None
    if st.button("Generate PDF", type="primary", disabled=index is None, key="gf_issued_generate") and index is not None:
        st.session_state.pop("gf_issued_pdf", None)
        pdf = None
        try:
            config, fresh_access = authorized_context(property_code, fresh=True)
            if fresh_access != access:
                raise FolioError("Your access changed. Search again.")
            with st.spinner("Loading billing detail and preparing the PDF…"):
                row = rows[index]
                live_reservation_id = None
                try:
                    data, delivery = _build_issued_pdf(row, fresh_access, config)
                    diagnostic = False
                except FolioError:
                    delivery = None
                    reader = make_reader(config, fresh_access)
                    try:
                        data, diagnostic, live_reservation_id = _build_live_issued_pdf(row, reader)
                    finally:
                        reader.client.session.close()
                pdf = (pdf_key, data, diagnostic, delivery, live_reservation_id)
            st.session_state["gf_issued_pdf"] = pdf
        except FolioError as exc:
            st.warning(str(exc))
        except Exception:
            st.error("The selected folio PDF could not be generated.")
    if pdf and not pdf[2] and not pdf[3] and pdf[4] and rows[index].get("Confirmation number"):
        if st.button("Save Billing Record for Email", key=f"gf_save_issued_billing_{search_id}_{index}"):
            try:
                config, fresh_access = authorized_context(property_code, fresh=True)
                if fresh_access != access:
                    raise FolioError("Access changed.")
                with st.spinner("Verifying and saving the selected folio…"):
                    row = rows[index]
                    delivery = _save_issued_billing_record(row, fresh_access, config, pdf[4])
                pdf = (pdf_key, pdf[1], False, delivery, None)
                st.session_state["gf_issued_pdf"] = pdf
                st.success("Billing record saved. Review the PDF before preparing email.")
            except Exception:
                st.error("The billing record could not be prepared for email. Check the folio in OPERA before trying again.")

    if pdf:
        from streamlit_pdf_viewer import pdf_viewer
        diagnostic = pdf[2]
        if diagnostic:
            st.warning("OPERA returned transactions for this folio, but the account could not be fully reconciled. "
                       "This preview is for review only.")
        pdf_viewer(pdf[1], height=650, key=f"gf_issued_preview_{search_id}_{index}")
        prefix = "folio-preview" if diagnostic else "folio"
        filename = f"{prefix}-{rows[index]['Folio']}.pdf"
        st.download_button("Download preview PDF" if diagnostic else "Download PDF",
                           pdf[1], file_name=filename, mime="application/pdf", on_click="ignore")
        if not diagnostic and pdf[3]:
            _render_issued_email(access, rows[index], pdf[1], pdf[3], filename, pdf_key)
        elif not diagnostic:
            if pdf[4] and rows[index].get("Confirmation number"):
                st.caption("Choose Save Billing Record for Email to verify this folio and enable delivery tracking.")
            else:
                st.caption("Email preparation requires a confirmed reservation number for this folio.")


def _render_issued_email(access, row, pdf, contact, filename, pdf_key):
    from hashlib import sha256
    from uuid import uuid4

    from modules.reports.ohip_folios import authorized_context, make_reader
    from services.guest_folio_delivery import send_tracked
    from services.guest_folio_email import (
        delivery_available, email_identity, folio_subject, refresh_guest_email, valid_email,
    )

    # Keep previews and confirmations scoped to the current selection and exact bytes.
    digest = sha256(pdf).hexdigest()
    scope = sha256(repr((pdf_key, contact["snapshot_key"], digest)).encode()).hexdigest()
    key = f"gf_issued_email_{scope}"
    if not contact["profile_id"] and not contact["email"]:
        st.caption("The billing recipient could not be verified for this folio.")
        return
    with st.expander("Prepare Email"):
        st.caption(f"Confirmation: {contact['confirmation']} | Attachment: {filename}")
        state = st.session_state.setdefault(key, {})
        recipient_key = f"{key}_recipient"
        if st.button(
            "Refresh Email from OPERA", key=f"{key}_refresh",
            disabled=not contact["profile_id"] or bool(state.get("result")),
        ):
            try:
                config, fresh_access = authorized_context(access.hotel_id, fresh=True)
                if fresh_access != access:
                    raise ValueError("Access changed")
                reader = make_reader(config, fresh_access)
                try:
                    st.session_state[recipient_key] = refresh_guest_email(reader, contact["profile_id"]) or ""
                finally:
                    reader.client.session.close()
                state.pop("review", None)
            except Exception:
                st.error("Recipient email could not be refreshed. Verify the address in OPERA before continuing.")
                return

        recipient = valid_email(st.text_input("Recipient Email", value=contact["email"] or "", key=recipient_key))
        subject = st.text_input("Subject", value=folio_subject(contact["confirmation"]), key=f"{key}_subject").strip()
        available = delivery_available()
        if not available:
            st.warning("Email delivery is unavailable.")
        try:
            review = email_identity(scope, recipient, subject, pdf, filename)
        except ValueError:
            review = None
        if review is None:
            st.caption("Enter a valid recipient email and subject to prepare delivery.")

        if state.get("review") != review:
            state.pop("review", None)
        if state.get("result"):
            st.info(state["result"])
        if st.button("Prepare for Final Confirmation", key=f"{key}_prepare",
                     disabled=review is None or not available or bool(state.get("result"))):
            state.update(review=review, attempt=str(uuid4()))

        if review is None or state.get("review") != review:
            return
        st.info(f"To: {recipient} | Subject: {subject} | Attachment: {filename}")
        if st.button("Send Email Now", key=f"{key}_send", disabled=not available):
            state.pop("review", None)
            payload = {
                "id": state["attempt"], "hotel_id": access.hotel_id, "actor": access.subject_id,
                "reservation_id": contact["reservation_id"], "snapshot_key": contact["snapshot_key"],
                "confirmation": contact["confirmation"], "window_number": row["Window"],
                "folio_number": row["Folio"], "folio_type": 1, "renderer_context": f"issued:{row['Issue date']}",
                "attachment_sha256": digest, "recipient": recipient,
            }
            with st.status("Preparing delivery") as progress:
                try:
                    state["result"] = send_tracked(
                        delivery_repository(access), payload, recipient, subject, pdf, filename,
                        progress=progress.write,
                    )
                except Exception:
                    state["result"] = "Delivery status unavailable. Check tracking before repeating."
            st.rerun()


def delivery_repository(access):
    from services.guest_folio_delivery import DeliveryRepository
    from services.database import get_supabase
    from modules.reports.ohip_folios import authorized_context
    return DeliveryRepository(get_supabase(), lambda: authorized_context(access.hotel_id, fresh=True)[1], access)


def render_delivery_tracking(property_code):
    from modules.reports.ohip_folios import authorized_context
    from services.guest_folio_delivery import delivery_status
    confirmation = st.text_input("Filter exact confirmation")
    recipient = st.text_input("Filter exact recipient")
    page = st.number_input("History page", min_value=1, value=1, step=1)
    try:
        _, access = authorized_context(property_code)
        rows = delivery_repository(access).browse(page, confirmation, recipient)
    except Exception:
        st.info("Status unavailable. Delivery tracking could not be loaded.")
        return
    status = st.selectbox("Delivery status on this page", ["All", "Sending", "Sent", "Failed", "Uncertain"])
    filtered = [a for a in rows if status == "All" or delivery_status([a]) == status]
    st.caption("100 attempts per page, newest first. Sent means SMTP acceptance; inbox delivery is not verified.")
    st.dataframe([{"Status": delivery_status([a]), "Confirmation": a['confirmation'],
        "Folio": a['folio_number'], "Window": a['window_number'], "Type": a['folio_type'],
        "Recipient": a['recipient'], "Timestamp": a['created_at'], "Actor": a['actor']}
        for a in filtered], hide_index=True)
    for a in filtered:
        with st.expander(a['confirmation'] + " | " + a['created_at']):
            st.dataframe(sorted(a['gf_delivery_events'], key=lambda e: e['occurred_at']), hide_index=True)
