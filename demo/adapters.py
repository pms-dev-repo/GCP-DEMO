"""Service adapters for the isolated, synthetic GCPHotel instance."""
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from uuid import uuid4
import os

import streamlit as st

from demo.fixtures import HOTEL, guests, planner_snapshot
from demo.memory import session_store


LOCAL_URL = "http://127.0.0.1:8510"


def log_delivery(channel, **message):
    session_store().outbox.append({"channel": channel, **message})


def ensure_staff_session():
    if current_user() is None:
        from services.auth_service import _profile_from_row

        row = session_store().rows["app_users"][0]
        row["last_login_at"] = datetime.now(timezone.utc).isoformat()
        st.session_state.auth_user = _profile_from_row(row)
    st.session_state["_demo_auto_access"] = True
    return True


def current_user():
    return st.session_state.get("auth_user")


def sign_out():
    st.session_state.clear()


def password_reset(email):
    from services.auth_service import validate_company_email
    log_delivery("password reset", to=validate_company_email(email))


def update_password(password):
    st.session_state["_demo_password"] = password


def verify_email_token(*_):
    from services.auth_service import AuthenticationError
    raise AuthenticationError("Demo access uses the local demonstration account.")


def invite_user(email, full_name, role):
    from services.auth_service import AuthenticationError, ROLES, require_hotel_admin, validate_company_email
    require_hotel_admin()
    email = validate_company_email(email)
    if role not in ROLES or any(row["email"] == email for row in session_store().rows["app_users"]):
        raise AuthenticationError("The invitation could not be queued.")
    session_store().table("app_users").insert({
        "email": email, "full_name": full_name, "role": role, "status": "Active",
        "hotel_id": HOTEL, "invitation_state": "Pending",
    }).execute()
    log_delivery("invitation", to=email)


def reservation_rows(*args, **kwargs):
    return list(guests())


def transport_rows(client_code, business_date=None):
    from services.guest_transportation_service import _merge_assignments
    today = (business_date or date.today()).isoformat()
    rows = [g for g in guests() if g["stay"][
        "arrival_date" if g["movement"] == "Arrivals" else "departure_date"] == today]
    return _merge_assignments(client_code, rows)


def load_sms_departures(client_code, departure_date):
    from services.guest_sms_service import phone_hash
    from services.twilio_service import mask_phone_number
    return [
        {**g, "phone_hash": phone_hash(g["phone"]), "phone_masked": mask_phone_number(g["phone"]),
         "eligible": True, "ineligible_reason": ""}
        for g in guests()
        if g["movement"] == "Departures" and g["stay"]["departure_date"] == departure_date.isoformat()
    ]


load_sms_departures.clear = lambda *_: None


def simulate_sms(*, to, body, client=None):
    from services.twilio_service import SMSResult
    sid = "DEMO-" + str(uuid4())
    log_delivery("sms", to=to, body=body, sid=sid)
    return SMSResult(sid, "accepted", to, "+12025550109")


def simulate_email(to, subject, body, request_id, pdf=None, *, attachment_filename="", progress=None, settings_prefix=""):
    log_delivery("email", to=to, subject=subject, body=body, request_id=request_id,
                 attachment_name=attachment_filename, attachment_sha256=sha256(pdf).hexdigest() if pdf else None)
    if progress:
        progress("Demo delivery accepted")


def mail_settings(prefix="FRONT_DESK"):
    sender = "frontdesk@hotel.example"
    return {"enabled": True, "sender": sender, "host": "localhost", "port": 25,
            "user": sender, "password": "unused-demo", "starttls": False}


def document_paths(original):
    def paths():
        code, templates, _ = original()
        if "_demo_document_dir" not in st.session_state:
            st.session_state["_demo_document_dir"] = TemporaryDirectory(prefix="gcphotel-demo-")
        return code, templates, Path(st.session_state["_demo_document_dir"].name)
    return paths


def planner_excel(client_code, business_date):
    from modules.guest_transportation.daily_planner_excel import build_daily_planner_excel
    snapshot = planner_snapshot(business_date.isoformat())
    return build_daily_planner_excel(business_date, snapshot["figures"], snapshot["arrivals"],
                                     snapshot["departures"], snapshot["celebrations"])


def convert_pdf(source):
    from demo.documents import render_docx_pdf
    from services import document_service
    return render_docx_pdf(document_service._validate_docx_path(source))


def folio_access(property_code, **kwargs):
    from core.config import load_client_config
    from services.guest_folios_models import AccessContext, AccessState
    from services.guest_folios_ohip import FolioError
    user = current_user()
    if property_code != HOTEL or user is None:
        raise FolioError("Guest Folios access denied for this user/property.")
    return load_client_config(HOTEL), AccessContext(user.id, HOTEL, AccessState.ALLOWED)


def folio_pdf(row, access, config):
    from services.guest_billing import BillingTransaction, BillingWindow, Integrity
    from services.guest_folios_models import Money, ReservationRef, ReservationSummary
    from services.issued_folio_pdf import build_issued_folio_pdf

    number = row["Folio"]
    guest = next(g for g in guests() if g["confirmation_number"] == row["Confirmation number"])
    issue_date = row["Issue date"]
    amount = Decimal(row["Amount"])
    money = Money(amount, "USD")
    parts = (HOTEL, guest["id"], row["Window"])
    entries = [
        BillingTransaction(*parts, "1", issue_date, issue_date, None, "1000", "Room and taxes",
                           "Charge", money, None, money, amount, folio_id=number),
        BillingTransaction(*parts, "2", issue_date, issue_date, None, "9106", "VISA",
                           "Payment", None, money, money, -amount, folio_id=number),
    ]
    reservation = ReservationSummary(
        ReservationRef(HOTEL, guest["id"], confirmation=guest["confirmation_number"]),
        guest_name=guest["full_name"], room=guest["room"],
        arrival=date.fromisoformat(guest["stay"]["arrival_date"]),
        departure=date.fromisoformat(issue_date),
    )
    window = BillingWindow(row["Window"], entries, balance=Money(Decimal("0"), "USD"),
                           status=Integrity.COMPLETE, terminal=True)
    pdf = build_issued_folio_pdf(
        row, reservation, window, cards={"2": "XXXXXXXX0101"}, cashiers={"2": "01 · Demo Cashier"}
    )
    return pdf, {"snapshot_key": f"demo:{number}", "confirmation": guest["confirmation_number"],
                 "reservation_id": guest["id"], "profile_id": None, "email": guest["email"]}


def install():
    from services import settings

    safe_settings = {
        "AUTH_ALLOWED_DOMAIN": "hotel.example", "AUTH_REDIRECT_URL": LOCAL_URL,
        "FRONT_DESK_PUBLIC_URL": LOCAL_URL, "FRONT_DESK_EMAIL_ENABLED": True,
        "GCP_GUEST_LETTER_EMAIL_ENABLED": True, "GCP_GUEST_LETTER_EMAIL_SEND_ENABLED": True,
    }
    settings.get_setting = lambda name, default="": safe_settings.get(name, default)
    os.environ.update(GCP_CLIENT=HOTEL, GCP_ENV="cloud", GCP_GUEST_LETTER_REVISIONS="1")

    from services import database
    database.get_supabase = database.get_reports_supabase = session_store

    def unavailable(*args, **kwargs):
        raise RuntimeError("This service is unavailable in the offline demo.")

    database.create_user_supabase = database.create_client = unavailable

    from services import auth_service as auth
    auth.AUTH_COOKIE_NAME = "gcp_demo_session"
    auth.current_user = current_user
    auth.sign_in, auth.sign_out = unavailable, sign_out
    auth.restore_session_from_cookie = lambda _: None
    auth.request_password_reset = password_reset
    auth.verify_email_token, auth.update_password = verify_email_token, update_password
    auth.invite_user = invite_user
    from components import authentication
    authentication.render_auth_gate = ensure_staff_session

    from services import guest_letter_branding
    guest_letter_branding.LOGO = guest_letter_branding.LOGO.with_name("gcp_logo.png")
    from services import document_service, front_desk_mail, ohip_client, ohip_config, twilio_service
    from services import guest_service, guest_sms_service, guest_transportation_service, daily_planner_sync
    from services import openflights_service

    ohip_config.load_ohip_config = unavailable
    ohip_client.OhipClient = unavailable
    front_desk_mail.send_email, front_desk_mail.mail_settings = simulate_email, mail_settings
    twilio_service.send_sms, twilio_service.get_twilio_client = simulate_sms, unavailable
    guest_sms_service.send_sms, guest_sms_service.load_sms_departures = simulate_sms, load_sms_departures
    guest_service.load_guests = reservation_rows
    guest_service._load_demo_guests = reservation_rows
    guest_service.load_room_type_descriptions = lambda _: {"DLX": "Deluxe Room"}
    guest_transportation_service.load_transportation_guests = transport_rows
    daily_planner_sync.sync_daily_planner = lambda _: {"rows_loaded": len(session_store().rows["vw_daily_figures"])}
    openflights_service._download = lambda _: []
    document_service._client_paths = document_paths(document_service._client_paths)
    document_service.generate_guest_pdf = convert_pdf

    from modules.guest_transportation import daily_planner_excel
    daily_planner_excel.load_daily_planner_excel = planner_excel
    from services import guest_folio_email
    guest_folio_email.folio_subject = lambda confirmation: f"GCPHotel Folio — Confirmation {confirmation}"
    guest_folio_email.ATTACHMENT_BODY = "Please find your GCPHotel folio attached."

    # Import consumers after the service ports have been wired.
    for module in ("services.guest_letter_pdf", "modules.reports.ohip_folios", "modules.reports.folio_storage"):
        __import__(module)
    from modules.reports import folio_storage, ohip_folios
    ohip_folios.authorized_context, ohip_folios.make_reader = folio_access, unavailable
    folio_storage._build_issued_pdf = folio_pdf
