from dataclasses import dataclass
from uuid import uuid4

import streamlit as st

from core.module_registry import MODULES, get_module
from services.demo import record, store
from utils.state import reset_client_state


@dataclass(frozen=True)
class DemoUser:
    id: str = "demo-host"
    hotel_id: str = "demo"
    full_name: str = "Hotel Host"
    role: str = "Hotel Admin"


def current_user():
    return DemoUser() if st.session_state.get("demo_authenticated") else None


def module_allowed(role, key, hotel_id):
    return hotel_id == "demo" and role == DemoUser.role and get_module(key) is not None


def sign_out():
    reset_client_state()
    st.session_state.pop("demo_data", None)
    st.session_state.pop("demo_authenticated", None)


ROLES = ("Hotel Admin", "Manager", "Front Desk")
CONFIGURABLE_ROLES = ROLES[1:]
ADMIN_ONLY_MODULES = {"administration"}
PASSWORD_POLICY = "The password shown here is a fictitious demo value."


class AuthenticationError(Exception):
    """A simulated staff action could not be completed."""


def require_hotel_admin():
    user = current_user()
    if not user:
        raise AuthenticationError("Enter the demo to manage fictitious staff.")
    return user


def _staff():
    return store().setdefault("staff_accounts", {
        "demo-host": {"id": "demo-host", "full_name": "Hotel Host", "email": "staff@example.invalid",
                      "role": "Hotel Admin", "status": "Active"},
        "demo-manager": {"id": "demo-manager", "full_name": "Jordan Demo", "email": "jordan@example.invalid",
                         "role": "Manager", "status": "Active", "invitation_state": "Pending"},
        "demo-front-desk": {"id": "demo-front-desk", "full_name": "Alex Demo", "email": "alex@example.invalid",
                            "role": "Front Desk", "status": "Active"},
    })


def list_users(*, include_invitation_status=False):
    require_hotel_admin()
    return list(_staff().values())


def _staff_member(user_id):
    require_hotel_admin()
    user = _staff().get(user_id)
    if not user:
        raise AuthenticationError("The fictitious staff account could not be found.")
    return user


def invite_user(email, full_name, role):
    require_hotel_admin()
    email = email.strip().lower()
    if not email.endswith("@example.invalid") or email.count("@") != 1 or not email.split("@")[0]:
        raise AuthenticationError("Enter a fictitious address ending in @example.invalid.")
    if any(user["email"] == email for user in _staff().values()):
        raise AuthenticationError("That fictitious address is already in use.")
    user_id = uuid4().hex
    _staff()[user_id] = {"id": user_id, "email": email, "full_name": full_name, "role": role,
                         "status": "Active", "invitation_state": "Pending"}
    record("Staff invitation", email, role)


def update_user_profile(user_id, role, status):
    user = _staff_member(user_id)
    if user_id == current_user().id and (role, status) != ("Hotel Admin", "Active"):
        raise AuthenticationError("The active demo host must remain an administrator.")
    user.update(role=role, status=status)
    record("Updated staff", user["email"], f"{role} · {status}")


def resend_user_invitation(user_id):
    user = _staff_member(user_id)
    record("Staff invitation", user["email"], "Resend")


def send_user_password_reset(email):
    require_hotel_admin()
    record("Staff password reset", email, "Recovery email simulated")


def can_set_temporary_password(user):
    return user["status"] == "Active"


def requires_password_reset_reauthentication(user):
    return False


def set_temporary_password(user_id, password, **_):
    user = _staff_member(user_id)
    record("Staff temporary password", user["email"], "Simulated")
    return "GCP-DEMO-only" if password is None else None


def role_permissions(hotel_id, role):
    require_hotel_admin()
    default = {module.key for module in MODULES if module.key not in ADMIN_ONLY_MODULES
               and (role == "Manager" or module.section in {"main", "front_desk"})}
    return store().get("roles", {}).get(role, default)


def update_role_permissions(role, modules):
    require_hotel_admin()
    if role not in CONFIGURABLE_ROLES:
        raise AuthenticationError("Select a configurable role.")
    store().setdefault("roles", {})[role] = set(modules) - ADMIN_ONLY_MODULES
    record("Updated permissions", role, ", ".join(sorted(modules)))
