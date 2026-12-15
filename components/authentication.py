from base64 import b64encode

import streamlit as st

from core.config import BASE_DIR
from services.auth_service import current_user


def _apply_auth_styles() -> None:
    st.markdown(
        """
        <style>
        .stApp:has(.gcp-auth-page-marker){
            --gcp-auth-navy:#101c37;
            --gcp-auth-navy-mid:#17233e;
            --gcp-auth-hover:#1d2c4c;
            --gcp-auth-gold:#f2cf62;
            background:
                radial-gradient(circle at 12% 18%,rgba(23,35,62,.10),transparent 30%),
                linear-gradient(145deg,#f3f5f8 0%,#ffffff 58%,#eef2f6 100%);
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stHeader"],
        .stApp:has(.gcp-auth-page-marker) [data-testid="stSidebar"],
        .stApp:has(.gcp-auth-page-marker) [data-testid="stToolbar"]{
            display:none !important;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stMainBlockContainer"]{
            width:min(1160px,calc(100vw - 40px));
            max-width:1160px;
            padding:7vh 0 3rem;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stHorizontalBlock"]{
            align-items:stretch;
            gap:0 !important;
            border-radius:22px;
            box-shadow:0 24px 70px rgba(16,28,55,.18);
            overflow:hidden;
        }

        .stApp:has(.gcp-auth-page-marker)
        [data-testid="stColumn"]:has(.gcp-auth-brand-marker){
            min-height:610px;
            padding:64px 58px;
            background:
                radial-gradient(circle at 84% 15%,rgba(242,207,98,.16),transparent 26%),
                linear-gradient(145deg,var(--gcp-auth-navy),var(--gcp-auth-navy-mid));
        }

        .stApp:has(.gcp-auth-page-marker)
        [data-testid="stColumn"]:has(.gcp-auth-form-marker){
            min-height:610px;
            padding:56px 58px 46px;
            background:#ffffff;
        }

        .gcp-auth-logo{
            width:150px;
            height:auto;
            filter:brightness(0) invert(1);
        }

        .gcp-auth-eyebrow{
            margin-top:72px;
            color:var(--gcp-auth-gold);
            font-size:12px;
            font-weight:800;
            letter-spacing:1.8px;
            text-transform:uppercase;
        }

        .gcp-auth-brand-title{
            max-width:460px;
            margin-top:14px;
            color:#ffffff;
            font-size:38px;
            font-weight:760;
            line-height:1.12;
            letter-spacing:-.6px;
        }

        .gcp-auth-brand-copy{
            max-width:430px;
            margin-top:18px;
            color:#cbd3e2;
            font-size:15px;
            line-height:1.7;
        }

        .gcp-auth-property{
            display:inline-flex;
            align-items:center;
            gap:9px;
            margin-top:50px;
            padding:10px 14px;
            border:1px solid rgba(255,255,255,.18);
            border-radius:999px;
            color:#f8fafc;
            background:rgba(255,255,255,.07);
            font-size:12px;
            font-weight:700;
            letter-spacing:.35px;
        }

        .gcp-auth-property-dot{
            width:7px;
            height:7px;
            border-radius:50%;
            background:var(--gcp-auth-gold);
            box-shadow:0 0 0 4px rgba(242,207,98,.12);
        }

        .gcp-auth-kicker{
            color:#9b7a17;
            font-size:11px;
            font-weight:800;
            letter-spacing:1.5px;
            text-transform:uppercase;
        }

        .gcp-auth-title{
            margin-top:9px;
            color:#111827;
            font-size:30px;
            font-weight:760;
            line-height:1.2;
            letter-spacing:-.45px;
        }

        .gcp-auth-subtitle{
            margin:9px 0 28px;
            color:#6b7280;
            font-size:14px;
            line-height:1.55;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stTabs"] [role="tablist"]{
            gap:24px;
            margin-bottom:14px;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stTabs"] button[role="tab"]{
            height:42px;
            padding:0;
            color:#737b89;
            font-size:13px;
            font-weight:650;
        }

        .stApp:has(.gcp-auth-page-marker)
        [data-testid="stTabs"] button[role="tab"][aria-selected="true"]{
            color:var(--gcp-auth-navy);
            font-weight:750;
        }

        .stApp:has(.gcp-auth-page-marker) [data-baseweb="tab-highlight"]{
            height:3px;
            border-radius:3px;
            background:var(--gcp-auth-gold) !important;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stForm"]{
            padding:0;
            border:0;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stTextInput"]{
            margin-bottom:8px;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stTextInput"] label p{
            color:#303846;
            font-size:12px;
            font-weight:700;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stTextInput"] input{
            min-height:46px;
            padding:0 14px;
            border:1px solid #d4d9e1;
            border-radius:9px;
            background:#fbfcfd;
            color:#111827;
            font-size:14px;
            box-shadow:none;
        }

        .stApp:has(.gcp-auth-page-marker) [data-testid="stTextInput"] input:focus{
            border-color:#687493;
            box-shadow:0 0 0 3px rgba(23,35,62,.10);
        }

        .stApp:has(.gcp-auth-page-marker)
        div[data-testid="stFormSubmitButton"] button,
        .stApp:has(.gcp-auth-page-marker) div[data-testid="stButton"] button{
            min-height:46px;
            border:0;
            border-radius:9px;
            background:var(--gcp-auth-navy);
            color:#ffffff;
            font-size:13px;
            font-weight:750;
            box-shadow:0 7px 18px rgba(16,28,55,.18);
            transition:all .18s ease;
        }

        .stApp:has(.gcp-auth-page-marker)
        div[data-testid="stFormSubmitButton"] button:hover,
        .stApp:has(.gcp-auth-page-marker) div[data-testid="stButton"] button:hover{
            border:0;
            background:var(--gcp-auth-hover);
            color:#ffffff;
            transform:translateY(-1px);
            box-shadow:0 10px 22px rgba(16,28,55,.24);
        }

        .gcp-auth-footer{
            margin-top:30px;
            padding-top:20px;
            border-top:1px solid #edf0f3;
            color:#9ca3af;
            font-size:11px;
            text-align:center;
        }

        @media(max-width:850px){
            .stApp:has(.gcp-auth-page-marker) [data-testid="stMainBlockContainer"]{
                width:min(620px,calc(100vw - 24px));
                padding:18px 0 32px;
            }
            .stApp:has(.gcp-auth-page-marker) [data-testid="stHorizontalBlock"]{
                display:block;
                border-radius:16px;
            }
            .stApp:has(.gcp-auth-page-marker)
            [data-testid="stColumn"]:has(.gcp-auth-brand-marker){
                min-height:auto;
                padding:30px 30px 32px;
            }
            .stApp:has(.gcp-auth-page-marker)
            [data-testid="stColumn"]:has(.gcp-auth-form-marker){
                min-height:auto;
                padding:34px 30px 30px;
            }
            .gcp-auth-logo{width:112px;}
            .gcp-auth-eyebrow{margin-top:28px;}
            .gcp-auth-brand-title{font-size:28px;}
            .gcp-auth-property{margin-top:28px;}
        }
        </style>
        <span class="gcp-auth-page-marker"></span>
        """,
        unsafe_allow_html=True,
    )


def _render_brand_panel() -> None:
    logo_path = BASE_DIR / "assets" / "gcp_logo_vector.svg"
    try:
        logo_data = b64encode(logo_path.read_bytes()).decode("ascii")
        logo_html = (
            '<img class="gcp-auth-logo" '
            f'src="data:image/svg+xml;base64,{logo_data}" alt="GCP" />'
        )
    except OSError:
        logo_html = '<div class="gcp-auth-brand-title">GCP</div>'

    st.markdown(
        '<span class="gcp-auth-brand-marker"></span>'
        f'{logo_html}'
        '<div class="gcp-auth-eyebrow">Hospitality operations</div>'
        '<div class="gcp-auth-brand-title">Guest communication, beautifully coordinated.</div>'
        '<div class="gcp-auth-brand-copy">A secure workspace for hotel teams to manage guest communications, documents and daily operations.</div>'
        '<div class="gcp-auth-property"><span class="gcp-auth-property-dot"></span>GCP · COMMERCIAL DEMO</div>',
        unsafe_allow_html=True,
    )


def _render_form_header(title: str, subtitle: str) -> None:
    st.markdown(
        '<span class="gcp-auth-form-marker"></span>'
        '<div class="gcp-auth-kicker">Secure access</div>'
        f'<div class="gcp-auth-title">{title}</div>'
        f'<div class="gcp-auth-subtitle">{subtitle}</div>',
        unsafe_allow_html=True,
    )


def _render_footer() -> None:
    st.markdown(
        '<div class="gcp-auth-footer">Protected access · PMS Consulting and Support</div>',
        unsafe_allow_html=True,
    )


def _render_login() -> None:
    _render_form_header(
        "Welcome back",
        "Sign in with the prefilled fictitious account.",
    )
    login_tab, reset_tab = st.tabs(["Sign in", "Forgot password"])
    with login_tab:
        with st.form("gcp_login", clear_on_submit=True):
            st.text_input("Work email", "staff@example.invalid", disabled=True)
            st.text_input("Password", "demo", type="password", disabled=True)
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if submitted:
            st.session_state.demo_authenticated = True
            st.rerun()
    with reset_tab:
        with st.form("gcp_password_reset"):
            st.text_input("Work email", "staff@example.invalid", key="reset_email", disabled=True)
            submitted = st.form_submit_button("Send recovery email", use_container_width=True)
        if submitted:
            st.success("Recovery email simulated for the demo account.")
    _render_footer()


def render_auth_gate() -> bool:
    if current_user():
        return True
    _apply_auth_styles()
    brand_col, form_col = st.columns([1.08, 0.92], gap=None)
    with brand_col:
        _render_brand_panel()
    with form_col:
        _render_login()
    return False
