import streamlit as st

from components.administration_v2 import render_administration
from components.authentication import render_auth_gate
from components.header import render_header
from components.sidebar import render_sidebar
from core.config import get_active_client_code, load_client_config
from modules.communications.page import render as render_communications
from modules.confirmation_letters.page import render as render_confirmation_letters
from modules.dashboard.page import render as render_dashboard
from modules.demo_workspaces import (
    render_guest_letter_workspace, render_history,
)
from modules.guest_sms.production_page import render as render_sms
from modules.guest_transportation.page import render as render_transportation
from modules.registration_cards.page import render as render_registration
from modules.registration_cards.guest_form import render_guest_registration_form
from modules.reports.folio_storage import render as render_guest_folios
from modules.reports.page import render as render_reports
from modules.templates.page import render as render_templates
from services.demo import reservations
from utils.state import initialize_state
from utils.styles import apply_global_styles


st.set_page_config(page_title="GCP — Guest Communication Platform", page_icon="✉️",
                   layout="wide", initial_sidebar_state="expanded")
# Direct entry to the fictional New York demonstration.
if st.query_params.get("demo") == "transportation" and "active_page" not in st.session_state:
    st.session_state.update(demo_authenticated=True, active_client_code="harbor_demo",
                            active_page="guest_transportation")
if not render_auth_gate():
    st.stop()

if registration_token := st.query_params.get("registration_token"):
    render_guest_registration_form(registration_token)
    st.stop()

apply_global_styles()
st.session_state.setdefault("active_page", "dashboard")
initialize_state([])
render_header()
with st.sidebar:
    render_sidebar()

st.caption("Commercial demo · Fictitious data · Simulated delivery")
code = get_active_client_code()
guests = reservations(code)
page = st.session_state.active_page
if page == "dashboard":
    render_dashboard(guests)
elif page == "communications":
    render_communications(guests, workspace=render_guest_letter_workspace)
elif page == "confirmation_letters":
    render_confirmation_letters(guests)
elif page == "guest_folios":
    render_guest_folios(code)
elif page == "registration_cards":
    render_registration()
elif page == "settings":
    st.title("Settings")
    st.write(f"Property · {load_client_config()['client']['name']}")
    st.write("Mode · Fictitious fixtures and session storage")
elif page == "about":
    st.title("About GCP")
    st.write("Guest Communication Platform brings together guest communications and front desk workflows.")
else:
    renderers = {
        "administration": render_administration,
        "guest_sms": render_sms,
        "guest_transportation": render_transportation, "history": render_history,
        "reports": render_reports, "templates": render_templates,
    }
    renderers[page]()
