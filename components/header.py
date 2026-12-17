from __future__ import annotations

from base64 import b64encode
from datetime import datetime
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import streamlit as st
import streamlit.components.v1 as components

from components.online_help import render_online_help
from core.config import BASE_DIR, load_client_config
from services.auth_service import current_user


def _bind_header_controls() -> None:
    components.html(
        """
        <script>
        (() => {
            const parentDocument = window.parent.document;

            function bindControls() {
                const header = parentDocument.querySelector(".gcp-header");
                const sidebar = parentDocument.querySelector('[data-testid="stSidebar"]');

                if (!header || !sidebar) {
                    window.setTimeout(bindControls, 80);
                    return;
                }

                let button = header.querySelector(".gcp-header-menu-button");
                if (!button) {
                    button = parentDocument.createElement("button");
                    button.type = "button";
                    button.className = "gcp-header-menu-button";
                    button.setAttribute("aria-label", "Show or hide navigation");
                    button.setAttribute("title", "Show or hide navigation");
                    header.prepend(button);
                }

                function refreshIcon() {
                    const collapsed = parentDocument.body.classList.contains("gcp-sidebar-collapsed");
                    button.textContent = "☰";
                    button.setAttribute("aria-expanded", String(!collapsed));
                }

                button.onclick = () => {
                    parentDocument.body.classList.toggle("gcp-sidebar-collapsed");
                    refreshIcon();
                };

                refreshIcon();

                const profile = header.querySelector(".gcp-profile-sign-out");
                if (profile) {
                    profile.onclick = () => {
                        const signOut = parentDocument.querySelector(".st-key-gcp_sign_out button");
                        signOut?.click();
                    };
                }

                const help = header.querySelector(".gcp-header-help");
                if (help) {
                    help.onclick = () => {
                        parentDocument.querySelector(".st-key-gcp_online_help button")?.click();
                    };
                }
            }

            bindControls();
        })();
        </script>
        """,
        height=0,
        width=0,
    )


def render_header() -> None:
    config = load_client_config()
    client = config.get("client", {})
    branding = client.get("branding", {})

    timezone_name = str(client.get("timezone") or config.get("timezone") or "UTC")
    if st.session_state.get("active_page") == "guest_transportation" and not st.session_state.get("original_planner"):
        timezone_name = "America/New_York"

    try:
        local_now = datetime.now(ZoneInfo(timezone_name))
    except (ZoneInfoNotFoundError, ValueError, TypeError):
        local_now = datetime.now(ZoneInfo("UTC"))

    date_text = local_now.strftime("%A, %d %b, %Y")
    time_text = local_now.strftime("%I:%M %p").lstrip("0")
    timezone_abbr = local_now.tzname() or "UTC"

    product_name = escape(str(branding.get("product_name", "GCP")))
    product_subtitle = escape(str(branding.get("product_subtitle", "Guest Communication Platform")))
    user = current_user()
    profile_html = ""
    help_html = ""
    show_help = user is not None
    if show_help:
        help_html = (
            '<button type="button" class="gcp-header-help" aria-label="Help" '
            'aria-haspopup="dialog" title="Online Help">'
            '<span aria-hidden="true">?</span></button>'
        )
    if user is not None:
        initials = "".join(part[0] for part in user.full_name.split()[:2]).upper()
        profile_html = (
            '<button type="button" class="gcp-user gcp-profile-sign-out" title="Reset session">'
            f'<span class="gcp-avatar" aria-hidden="true">{escape(initials)}</span>'
            '<span class="gcp-user-info">'
            f'<span class="gcp-username">{escape(user.full_name)}</span>'
            f'<span class="gcp-user-role">{escape(user.role)}</span>'
            '</span><span class="gcp-sign-out-label">Reset session</span></button>'
        )

    logo_path = BASE_DIR / "assets" / "gcp_logo_vector.svg"
    try:
        logo_data = b64encode(logo_path.read_bytes()).decode("ascii")
        brand_html = (
            '<img class="gcp-brand-logo" '
            f'src="data:image/svg+xml;base64,{logo_data}" '
            f'alt="{product_name}" />'
        )
    except OSError:
        brand_html = f'<div class="gcp-brand">{product_name}</div>'

    header_html = (
        '<div class="gcp-header">'
        '<div class="gcp-header-left">'
        f'{brand_html}'
        '<div class="gcp-divider"></div>'
        f'<div class="gcp-product-name">{product_subtitle}</div>'
        '</div>'
        '<div class="gcp-header-right">'
        '<div class="gcp-date-time">'
        f'<div class="gcp-date">{escape(date_text)}</div>'
        '<div class="gcp-time">'
        f'{escape(time_text)}'
        f'<span class="gcp-tz">{escape(timezone_abbr)}</span>'
        '</div></div>'
        f'{profile_html}{help_html}</div></div>'
    )

    st.markdown(header_html, unsafe_allow_html=True)
    _bind_header_controls()
    if show_help and st.button("Online Help", key="gcp_online_help"):
        render_online_help()
