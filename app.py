from __future__ import annotations

import streamlit as st

from components.administration_v2 import render_administration
from components.authentication import render_auth_gate
from components.header import render_header
from components.sidebar import render_sidebar
from modules.templates.page import render as render_template_studio
from modules.front_desk.page import render as render_front_desk
from core.config import (
    enabled_modules,
    get_clients_for_hotel_id,
    load_client_config,
)
from modules.communications.page import render as render_communications
from modules.dashboard.page import render as render_dashboard
from modules.guest_transportation.page import render as render_guest_transportation
from modules.guest_sms.production_page import render as render_guest_sms
from modules.flight_center.page import render as render_flight_center
from modules.confirmation_letters.page import render as render_confirmation_letters
from modules.registration_cards.guest_form import (
    render_guest_registration_form,
)
from modules.registration_cards.page import render as render_registration_cards
from modules.reports.page import render as render_reports
from modules.reports.folios import render_guest_folios
from modules.reports.service import report_property_code
from modules.shared_placeholder import render_module_placeholder
from services.guest_service import load_guests
from services.auth_service import current_user, module_allowed
from utils.state import initialize_state
from utils.styles import apply_global_styles

st.set_page_config(
    page_title="GCP — Guest Communication Platform",
    page_icon="✉️",
    layout="wide",
    initial_sidebar_state="expanded",
)

registration_token = st.query_params.get("registration_token")
if registration_token:
    render_guest_registration_form(str(registration_token))
    st.stop()

if not render_auth_gate():
    st.stop()

authenticated_user = current_user()
authorized_clients = get_clients_for_hotel_id(authenticated_user.hotel_id)
if not authorized_clients:
    st.error("No GCP property is assigned to this account.")
    st.stop()
authorized_codes = {item["code"] for item in authorized_clients}

# The active property must be resolved before loading configuration or guests.
st.session_state.setdefault(
    "active_client_code",
    authorized_clients[0]["code"],
)
if st.session_state.active_client_code not in authorized_codes:
    st.session_state.active_client_code = authorized_clients[0]["code"]

client_code = str(st.session_state.active_client_code)
config = load_client_config(client_code)
active_modules = enabled_modules(config)

apply_global_styles()

# Initialize date filters before querying a live provider. Demo providers ignore
# these optional ranges and retain their existing in-memory filtering behavior.
initialize_state([])

# Always open Dashboard on the first run of a browser session.
# A full browser refresh (F5) creates a new Streamlit session, so this
# sends the user back to Dashboard without affecting normal navigation.
if not st.session_state.get("gcp_session_initialized", False):
    st.session_state.active_page = (
        "dashboard"
        if "dashboard" in active_modules
        else next(iter(active_modules), "about")
    )
    st.session_state.gcp_session_initialized = True

# If the selected page is not enabled for the active property,
# return to Dashboard when available.
elif (
    st.session_state.get("active_page") not in active_modules
    or not module_allowed(
        authenticated_user.role,
        st.session_state.get("active_page", ""),
        authenticated_user.hotel_id,
    )
):
    st.session_state.active_page = (
        "dashboard"
        if "dashboard" in active_modules
        else next(iter(active_modules), "about")
    )

render_header()

with st.sidebar:
    render_sidebar()

active_page = st.session_state.active_page

guests = []
# These workspaces load their own property-scoped data when needed.
if active_page not in {
    "guest_sms", "guest_folios", "templates", "guest_transportation", "reports",
    "administration"
} and (active_page != "confirmation_letters" or client_code in {"sandy_lane", "GCPHOTEL"}):
    try:
        guests = load_guests(
            client_code,
            arrival_from=st.session_state.applied_arrival_from,
            arrival_to=st.session_state.applied_arrival_to,
            departure_from=st.session_state.applied_departure_from,
            departure_to=st.session_state.applied_departure_to,
        )
    except Exception:
        if active_page not in {"communications", "confirmation_letters"}:
            raise
        st.error("Guest reservations could not be loaded. Please try again.")
        guests = []

if active_page == "dashboard":
    render_dashboard(guests)
elif active_page == "communications":
    # Bind provenance to the active property used by the existing guest loader.
    guests = [{"client_code": client_code, **guest} for guest in guests]
    render_communications(guests)
elif active_page == "guest_folios":
    property_code = report_property_code(client_code, config)
    property_name = str((config.get("client") or {}).get("name") or property_code)
    render_guest_folios(property_code, property_name)
elif active_page == "guest_sms":
    render_guest_sms()
elif active_page == "confirmation_letters":
    guests = [{**guest, "client_code": client_code} for guest in guests]
    render_confirmation_letters(guests if client_code in {"sandy_lane", "GCPHOTEL"} else None)
elif active_page == "registration_cards":
    render_registration_cards()
elif active_page == "checkout":
    render_front_desk("checkout")
elif active_page == "guest_transportation":
    render_guest_transportation()
elif active_page == "flight_center":
    render_flight_center()
elif active_page == "reports":
    render_reports()
elif active_page == "administration":
    render_administration()
elif active_page == "templates":
    render_template_studio()
else:
    titles = {
        "dashboard": "Dashboard",
        "history": "Document History",
        "settings": "Settings",
        "about": "About GCP",
    }
    render_module_placeholder(
        titles.get(active_page, "GCP"),
        "This module is enabled and ready for its implementation phase.",
    )
