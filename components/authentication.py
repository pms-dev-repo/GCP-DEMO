from __future__ import annotations

from base64 import b64encode
from datetime import datetime, timedelta
from time import sleep

import extra_streamlit_components as stx
import streamlit as st

from core.config import BASE_DIR
from services.auth_service import (
    AUTH_COOKIE_DAYS,
    AUTH_COOKIE_NAME,
    AuthenticationError,
    current_user,
    request_password_reset,
    restore_session_from_cookie,
    sign_in,
    update_password,
    verify_email_token,
)


AUTH_COOKIE_PROBE_KEY = "auth_cookie_probe_complete"
AUTH_COOKIE_PROBE_SECONDS = 0.45


def _sync_browser_session(cookie_manager: stx.CookieManager) -> None:
    if st.session_state.pop("auth_cookie_to_delete", False):
        cookie_manager.delete(AUTH_COOKIE_NAME, key="gcp_delete_auth_cookie")
    cookie_value = st.session_state.pop("auth_cookie_to_set", None)
    if cookie_value:
        cookie_manager.set(
            AUTH_COOKIE_NAME,
            cookie_value,
            key="gcp_set_auth_cookie",
            path="/",
            expires_at=datetime.now() + timedelta(days=AUTH_COOKIE_DAYS),
            secure=True,
            same_site="strict",
        )


def _should_wait_for_browser_session(
    cookie_value: str,
    token_hash: str,
    probe_complete: bool,
) -> bool:
    """Allow the browser component one render to return its cookie value."""
    return not cookie_value and not token_hash and not probe_complete


def _render_session_loading() -> None:
    st.markdown(
        """
        <style>
        .stApp:has(.gcp-session-loading-marker){
            background:#f7f9fc;
        }
        .stApp:has(.gcp-session-loading-marker) [data-testid="stHeader"],
        .stApp:has(.gcp-session-loading-marker) [data-testid="stSidebar"],
        .stApp:has(.gcp-session-loading-marker) [data-testid="stToolbar"]{
            display:none !important;
        }
        .stApp:has(.gcp-session-loading-marker) [data-testid="stMainBlockContainer"]{
            display:flex;
            min-height:100vh;
            align-items:center;
            justify-content:center;
            padding:0;
        }
        .gcp-session-loading{
            display:flex;
            flex-direction:column;
            align-items:center;
            gap:15px;
            color:#101c37;
        }
        .gcp-session-loading-logo{
            font-size:42px;
            font-weight:800;
            letter-spacing:3px;
        }
        .gcp-session-loading-bar{
            width:112px;
            height:3px;
            overflow:hidden;
            border-radius:999px;
            background:#e1e6ee;
        }
        .gcp-session-loading-bar::after{
            display:block;
            width:45%;
            height:100%;
            border-radius:inherit;
            background:#d4ae38;
            content:"";
            animation:gcp-session-loading 1s ease-in-out infinite;
        }
        .gcp-session-loading-copy{
            color:#7a8495;
            font-size:12px;
            letter-spacing:.3px;
        }
        @keyframes gcp-session-loading{
            from{transform:translateX(-110%)}
            to{transform:translateX(245%)}
        }
        </style>
        <span class="gcp-session-loading-marker"></span>
        <div class="gcp-session-loading">
            <div class="gcp-session-loading-logo">GCP</div>
            <div class="gcp-session-loading-bar"></div>
            <div class="gcp-session-loading-copy">Restoring secure session…</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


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
        '<div class="gcp-auth-property"><span class="gcp-auth-property-dot"></span>SANDY LANE · PRODUCTION</div>',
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


def _render_password_setup(token_hash: str, token_type: str) -> None:
    _render_form_header(
        "Set your password",
        "Create a secure password to complete access to your GCP account.",
    )
    if not st.session_state.get("auth_recovery_access_token"):
        st.info(
            "For your security, continue manually before this one-time link "
            "is verified."
        )
        if st.button(
            "Continue",
            type="primary",
            use_container_width=True,
            key="verify_auth_email_link",
        ):
            try:
                verify_email_token(token_hash, token_type)
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.rerun()
        if st.button("Back to sign in", key="leave_auth_email_link"):
            st.query_params.pop("token_hash", None)
            st.query_params.pop("type", None)
            st.rerun()
        _render_footer()
        return

    with st.form("password_setup"):
        password = st.text_input("New password", type="password")
        confirmation = st.text_input("Confirm password", type="password")
        submitted = st.form_submit_button(
            "Save password",
            type="primary",
            use_container_width=True,
        )
    if submitted:
        if password != confirmation:
            st.error("Passwords do not match.")
            return
        try:
            update_password(password)
        except AuthenticationError as exc:
            st.error(str(exc))
            return
        st.session_state.auth_password_updated = True
        st.query_params.clear()
        st.rerun()
    _render_footer()


def _render_login() -> None:
    _render_form_header(
        "Welcome back",
        "Sign in with your PMS Consulting work account.",
    )
    if st.session_state.pop("auth_password_updated", False):
        st.success("Password saved. You can now sign in.")
    login_tab, reset_tab = st.tabs(["Sign in", "Forgot password"])
    with login_tab:
        with st.form("gcp_login"):
            email = st.text_input("Work email")
            password = st.text_input("Password", type="password")
            submitted = st.form_submit_button("Sign in", type="primary", use_container_width=True)
        if submitted:
            try:
                sign_in(email, password)
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.success("Signed in. Loading your workspace…")
    with reset_tab:
        with st.form("gcp_password_reset"):
            email = st.text_input("Work email", key="reset_email")
            submitted = st.form_submit_button("Send recovery email", use_container_width=True)
        if submitted:
            try:
                request_password_reset(email)
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.success("If the account exists, a recovery email has been sent.")
    _render_footer()


def render_auth_gate() -> bool:
    cookie_manager = stx.CookieManager(key="gcp_auth_cookie_manager")
    _sync_browser_session(cookie_manager)
    token_hash = str(st.query_params.get("token_hash", "")).strip()
    token_type = str(st.query_params.get("type", "")).strip()
    user = current_user()
    if not user:
        cookie_value = str(cookie_manager.get(AUTH_COOKIE_NAME) or "")
        if _should_wait_for_browser_session(
            cookie_value,
            token_hash,
            bool(st.session_state.get(AUTH_COOKIE_PROBE_KEY)),
        ):
            st.session_state[AUTH_COOKIE_PROBE_KEY] = True
            _render_session_loading()
            # The cookie manager is a browser component. Its first Python value
            # is an empty default; a short, one-time rerun gives the browser
            # enough time to return the actual cookie without flashing login.
            sleep(AUTH_COOKIE_PROBE_SECONDS)
            st.rerun()
        user = restore_session_from_cookie(cookie_value)
        _sync_browser_session(cookie_manager)
    if user:
        return True
    _apply_auth_styles()
    brand_col, form_col = st.columns([1.08, 0.92], gap=None)
    with brand_col:
        _render_brand_panel()
    with form_col:
        if token_hash:
            _render_password_setup(token_hash, token_type)
        else:
            _render_login()
    _sync_browser_session(cookie_manager)
    return False
