from __future__ import annotations

from html import escape
from typing import Any

import streamlit as st
from httpx import HTTPError
from postgrest.exceptions import APIError

from services.database import DatabaseConfigurationError

from core.module_registry import MODULES
from services.auth_service import (
    ADMIN_ONLY_MODULES,
    CONFIGURABLE_ROLES,
    AuthenticationError,
    ROLES,
    invite_user,
    list_users,
    require_hotel_admin,
    resend_user_invitation,
    role_permissions,
    send_user_password_reset,
    update_role_permissions,
    update_user_profile,
)


SECTION_LABELS = {
    "main": "Core workspace",
    "front_desk": "Front Desk Workspace",
    "guest_documents": "Guest communications",
    "front_office": "Front office",
    "management": "Management",
    "help": "Help & information",
}

ROLE_DESCRIPTIONS = {
    "Hotel Admin": "Superuser with full access to every enabled module, users and role settings.",
    "Manager": "Operational leadership access configured for this property.",
    "Front Desk": "Daily guest-service access configured for the front-office team.",
}


def _render_header() -> None:
    st.markdown(
        """
        <div style="margin-bottom:1.25rem">
          <div style="font-size:30px;font-weight:750;color:#101c37;line-height:1.15">
            Administration
          </div>
          <div style="color:#6b7280;font-size:14px;margin-top:7px">
            Manage staff accounts, roles and property access permissions.
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_user_metrics(users: list[dict[str, Any]]) -> None:
    active = sum(1 for user in users if user["status"] == "Active")
    pending = sum(1 for user in users if user.get("invitation_state") == "Pending")
    col1, col2, col3, col4 = st.columns(4, gap="small")
    col1.metric("Total users", len(users))
    col2.metric("Active", active)
    col3.metric("Pending invitations", pending)
    col4.metric("Roles", len(ROLES))


def _render_invitation_form(hotel_id: str) -> None:
    with st.expander("＋ Invite a new user", expanded=False):
        st.caption("Invitations are restricted to approved work email domains.")
        with st.form("invite_gcp_user", clear_on_submit=True):
            left, right = st.columns(2, gap="medium")
            with left:
                full_name = st.text_input("Full name")
                email = st.text_input("Work email", placeholder="name@sandylane.com")
            with right:
                role = st.selectbox("Role", ROLES)
                st.text_input("Property", value=hotel_id, disabled=True)
            submitted = st.form_submit_button(
                "Send invitation", type="primary", use_container_width=True
            )
        if submitted:
            if not full_name.strip():
                st.error("Full name is required.")
                return
            try:
                invite_user(email, full_name, role)
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.success("Invitation sent.")
                st.rerun()


def _render_user_editor(user: dict[str, Any]) -> None:
    label = str(user.get("full_name") or user["email"])
    email = str(user["email"])
    status = str(user["status"])
    role = str(user["role"])
    status_icon = "🟢" if status == "Active" else "⚪"
    last_login = str(user.get("last_login_at") or user.get("auth_last_sign_in") or "No sign-in recorded")
    invitation_state = user.get("invitation_state")

    with st.expander(f"{status_icon} {label}  ·  {role}"):
        st.markdown(
            f"**{escape(label)}**  \n{escape(email)}  \nLast login: {escape(last_login)}"
        )
        if invitation_state:
            st.caption(f"Invitation: {invitation_state}")
        statuses = ("Active", "Inactive")
        role_index = ROLES.index(role) if role in ROLES else 0
        status_index = statuses.index(status) if status in statuses else 0
        with st.form(f"edit_user_{user['id']}"):
            role_col, status_col = st.columns(2, gap="medium")
            with role_col:
                selected_role = st.selectbox("Role", ROLES, index=role_index)
            with status_col:
                selected_status = st.selectbox("Status", statuses, index=status_index)
            save = st.form_submit_button(
                "Save user", type="primary", use_container_width=True
            )
        if save:
            try:
                update_user_profile(str(user["id"]), selected_role, selected_status)
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.success("User updated.")
                st.rerun()

        if status == "Active" and invitation_state == "Pending" and st.button(
            "Resend invitation",
            key=f"resend_invite_{user['id']}",
            use_container_width=True,
        ):
            try:
                resend_user_invitation(str(user["id"]))
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.success("Invitation resent.")

        if st.button(
            "Send password reset",
            key=f"reset_{user['id']}",
            use_container_width=True,
        ):
            try:
                send_user_password_reset(email)
            except AuthenticationError as exc:
                st.error(str(exc))
            else:
                st.success("If the account exists, a recovery email has been sent.")


def _render_users(users: list[dict[str, Any]], hotel_id: str) -> None:
    _render_user_metrics(users)
    st.write("")
    _render_invitation_form(hotel_id)
    search = st.text_input(
        "Search users",
        placeholder="Search by name, email or role",
        key="admin_user_search",
    ).strip().lower()
    filtered = [
        user
        for user in users
        if not search
        or search in str(user.get("full_name") or "").lower()
        or search in str(user.get("email") or "").lower()
        or search in str(user.get("role") or "").lower()
    ]
    st.caption(f"Showing {len(filtered)} of {len(users)} users")
    if not filtered:
        st.info("No users match this search.")
        return
    for user in filtered:
        _render_user_editor(user)


def _render_role_summary() -> None:
    columns = st.columns(3, gap="small")
    for column, role in zip(columns, ROLES):
        with column:
            locked = " · SUPERUSER" if role == "Hotel Admin" else ""
            st.markdown(f"**{role}{locked}**")
            st.caption(ROLE_DESCRIPTIONS[role])


def _render_role_permissions() -> None:
    actor = require_hotel_admin()
    st.subheader("Roles & Permissions")
    st.caption(
        "Permissions apply to every user assigned to the selected role at this property."
    )
    _render_role_summary()
    st.divider()
    selected_role = st.segmented_control(
        "Select role",
        options=ROLES,
        default="Hotel Admin",
        key="admin_selected_role",
    ) or "Hotel Admin"

    if selected_role == "Hotel Admin":
        st.info(
            "Hotel Admin is the GCP superuser. It always has full access and its "
            "permissions cannot be reduced."
        )
        for section, label in SECTION_LABELS.items():
            section_modules = [module for module in MODULES if module.section == section]
            if not section_modules:
                continue
            st.markdown(f"**{label}**")
            cols = st.columns(2, gap="small")
            for index, module in enumerate(section_modules):
                with cols[index % 2]:
                    st.checkbox(
                        module.label,
                        value=True,
                        disabled=True,
                        key=f"admin_superuser_{module.key}",
                    )
        return

    if selected_role not in CONFIGURABLE_ROLES:
        st.error("This role cannot be configured.")
        return

    allowed = role_permissions(actor.hotel_id, selected_role)
    selected_modules: set[str] = set()
    with st.form(f"role_permissions_{selected_role}"):
        for section, label in SECTION_LABELS.items():
            section_modules = [
                module
                for module in MODULES
                if module.section == section and module.key not in ADMIN_ONLY_MODULES
            ]
            if not section_modules:
                continue
            st.markdown(f"**{label}**")
            cols = st.columns(2, gap="small")
            for index, module in enumerate(section_modules):
                with cols[index % 2]:
                    if st.checkbox(
                        module.label,
                        value=module.key in allowed,
                        key=f"role_{selected_role}_{module.key}",
                    ):
                        selected_modules.add(module.key)

        st.caption("Administration is reserved exclusively for Hotel Admin.")
        save = st.form_submit_button(
            "Save role permissions", type="primary", use_container_width=True
        )
    if save:
        try:
            update_role_permissions(selected_role, selected_modules)
        except AuthenticationError as exc:
            st.error(str(exc))
        except Exception:
            st.error("The role permissions could not be saved.")
        else:
            st.success(f"{selected_role} permissions updated.")
            st.rerun()


def render_administration() -> None:
    try:
        actor = require_hotel_admin()
    except AuthenticationError as exc:
        st.error(str(exc))
        return

    _render_header()
    try:
        users = list_users(include_invitation_status=True)
    except AuthenticationError as exc:
        st.error(str(exc))
        return
    except (DatabaseConfigurationError, HTTPError, APIError):
        st.error("Staff accounts could not be loaded. Please try again or contact your administrator.")
        return

    users_tab, roles_tab = st.tabs(["Users", "Roles & Permissions"])
    with users_tab:
        _render_users(users, actor.hotel_id)
    with roles_tab:
        _render_role_permissions()
