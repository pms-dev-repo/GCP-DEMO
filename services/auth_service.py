from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import logging
from secrets import token_urlsafe
from typing import Any

import streamlit as st
from supabase_auth.errors import AuthApiError

from core.module_registry import MODULES
from services.database import create_user_supabase, get_supabase
from services.settings import get_setting


ROLES = ("Hotel Admin", "Manager", "Front Desk")
CONFIGURABLE_ROLES = ("Manager", "Front Desk")
AUTH_COOKIE_NAME = "gcp_staff_session"
AUTH_COOKIE_DAYS = 7
ROLE_MODULES = {
    "Hotel Admin": None,
    "Manager": {"dashboard", "communications", "guest_sms", "guest_folios", "confirmation_letters", "registration_cards", "guest_transportation", "flight_center", "history", "reports", "templates", "about"},
    "Front Desk": {"dashboard", "communications", "guest_sms", "guest_folios", "confirmation_letters", "registration_cards", "guest_transportation", "flight_center", "history", "about"},
}
MODULE_KEYS = frozenset(module.key for module in MODULES)
ROLE_MODULES["Manager"].add("checkout")
ROLE_MODULES["Front Desk"].add("checkout")
ADMIN_ONLY_MODULES = frozenset({"administration"})


class AuthenticationError(RuntimeError):
    pass


@dataclass(frozen=True)
class AuthenticatedUser:
    id: str
    email: str
    full_name: str
    role: str
    status: str
    hotel_id: str


def _secret(name: str, default: str = "") -> str:
    return str(get_setting(name, default)).strip()


def allowed_domains() -> tuple[str, ...]:
    configured = _secret("AUTH_ALLOWED_DOMAIN", "pmsconsulting.cl,sandylane.com")
    return tuple(dict.fromkeys(
        domain for item in configured.split(",")
        if (domain := item.strip().lower().lstrip("@"))
    ))


def allowed_domain() -> str:
    """Return the primary domain for callers using the original setting."""
    return next(iter(allowed_domains()), "")


def redirect_url() -> str:
    return _secret("AUTH_REDIRECT_URL", "https://gcp-app.streamlit.app/")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_company_email(email: str) -> str:
    normalized = normalize_email(email)
    local, separator, domain = normalized.partition("@")
    domains = allowed_domains()
    if not separator or not local or any(char.isspace() for char in local) or domain not in domains:
        if not domains:
            raise AuthenticationError("No email domains are configured. Contact GCP support.")
        choices = " or ".join(f"@{allowed}" for allowed in domains)
        raise AuthenticationError(f"Use a work email address from {choices}.")
    return normalized


def _profile_from_row(row: dict[str, Any]) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=str(row["id"]),
        email=str(row["email"]),
        full_name=str(row.get("full_name") or row["email"]),
        role=str(row["role"]),
        status=str(row["status"]),
        hotel_id=str(row.get("hotel_id") or "SANDYL"),
    )


def _load_profile(user_id: str) -> AuthenticatedUser:
    response = get_supabase().table("app_users").select("*").eq("id", user_id).maybe_single().execute()
    if not response.data:
        raise AuthenticationError("Your account does not have a GCP profile.")
    profile = _profile_from_row(response.data)
    if profile.status != "Active":
        raise AuthenticationError("Your GCP account is inactive.")
    validate_company_email(profile.email)
    return profile


def _save_session(result: Any, profile: AuthenticatedUser) -> None:
    st.session_state.auth_access_token = result.session.access_token
    st.session_state.auth_refresh_token = result.session.refresh_token
    st.session_state.auth_user = profile
    st.session_state.auth_checked_at = datetime.now(timezone.utc).timestamp()


def _session_hash(token: str) -> str:
    return sha256(token.encode("utf-8")).hexdigest()


def _create_persistent_session(user_id: str, refresh_token: str) -> str:
    token = token_urlsafe(48)
    expires_at = datetime.now(timezone.utc) + timedelta(days=AUTH_COOKIE_DAYS)
    get_supabase().table("app_auth_sessions").insert(
        {
            "token_hash": _session_hash(token),
            "user_id": user_id,
            "refresh_token": refresh_token,
            "expires_at": expires_at.isoformat(),
        }
    ).execute()
    return token


def _queue_persistent_session(user_id: str, refresh_token: str) -> None:
    previous = str(st.session_state.get("auth_persistent_token") or "")
    if previous:
        try:
            get_supabase().table("app_auth_sessions").delete().eq(
                "token_hash", _session_hash(previous)
            ).execute()
        except Exception:
            pass
    token = _create_persistent_session(user_id, refresh_token)
    st.session_state.auth_persistent_token = token
    st.session_state.auth_cookie_to_set = token
    st.session_state.pop("auth_cookie_to_delete", None)


def restore_session_from_cookie(cookie_value: str) -> AuthenticatedUser | None:
    if not cookie_value:
        return None
    token_hash = _session_hash(cookie_value)
    try:
        response = (
            get_supabase()
            .table("app_auth_sessions")
            .select("user_id,refresh_token,expires_at")
            .eq("token_hash", token_hash)
            .maybe_single()
            .execute()
        )
        row = response.data
        if not row:
            raise AuthenticationError("Session not found.")
        expires_at = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
        if expires_at <= datetime.now(timezone.utc):
            raise AuthenticationError("Session expired.")

        client = create_user_supabase()
        result = client.auth.refresh_session(str(row["refresh_token"]))
        if not result.session or not result.user:
            raise AuthenticationError("Session expired.")
        profile = _load_profile(str(result.user.id))
        if profile.id != str(row["user_id"]):
            raise AuthenticationError("Session user mismatch.")
        _save_session(result, profile)
        st.session_state.auth_persistent_token = cookie_value
        get_supabase().table("app_auth_sessions").update(
            {
                "refresh_token": result.session.refresh_token,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("token_hash", token_hash).execute()
        return profile
    except Exception:
        try:
            get_supabase().table("app_auth_sessions").delete().eq(
                "token_hash", token_hash
            ).execute()
        except Exception:
            pass
        st.session_state.auth_cookie_to_delete = True
        return None


def sign_in(email: str, password: str) -> AuthenticatedUser:
    email = validate_company_email(email)
    client = create_user_supabase()
    try:
        result = client.auth.sign_in_with_password({"email": email, "password": password})
        if not result.session or not result.user:
            raise AuthenticationError("Invalid email or password.")
        profile = _load_profile(str(result.user.id))
    except AuthenticationError:
        raise
    except Exception as exc:
        raise AuthenticationError("Invalid email or password.") from exc

    _save_session(result, profile)
    try:
        _queue_persistent_session(profile.id, result.session.refresh_token)
    except Exception as exc:
        sign_out()
        raise AuthenticationError(
            "Persistent login is not configured. Contact GCP support."
        ) from exc
    try:
        get_supabase().table("app_users").update(
            {"last_login_at": datetime.now(timezone.utc).isoformat()}
        ).eq("id", profile.id).execute()
    except Exception:
        # A telemetry update must never invalidate an otherwise valid login.
        pass
    return profile


def current_user() -> AuthenticatedUser | None:
    profile = st.session_state.get("auth_user")
    if not isinstance(profile, AuthenticatedUser):
        return None
    checked_at = float(st.session_state.get("auth_checked_at", 0))
    if datetime.now(timezone.utc).timestamp() - checked_at < 300:
        return profile
    access = st.session_state.get("auth_access_token")
    refresh = st.session_state.get("auth_refresh_token")
    if not access or not refresh:
        sign_out()
        return None
    try:
        result = create_user_supabase().auth.set_session(access, refresh)
        if not result.session or not result.user:
            raise AuthenticationError("Session expired.")
        profile = _load_profile(str(result.user.id))
        _save_session(result, profile)
        persistent_token = str(st.session_state.get("auth_persistent_token") or "")
        if persistent_token:
            get_supabase().table("app_auth_sessions").update(
                {
                    "refresh_token": result.session.refresh_token,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("token_hash", _session_hash(persistent_token)).execute()
        return profile
    except Exception:
        sign_out()
        return None


def sign_out() -> None:
    persistent_token = str(st.session_state.get("auth_persistent_token") or "")
    if persistent_token:
        try:
            get_supabase().table("app_auth_sessions").delete().eq(
                "token_hash", _session_hash(persistent_token)
            ).execute()
        except Exception:
            pass
    st.session_state.pop("auth_access_token", None)
    st.session_state.pop("auth_refresh_token", None)
    st.session_state.pop("auth_user", None)
    st.session_state.pop("auth_checked_at", None)
    st.session_state.pop("auth_persistent_token", None)
    st.session_state.pop("auth_cookie_to_set", None)
    st.session_state.auth_cookie_to_delete = True


def request_password_reset(email: str) -> None:
    email = validate_company_email(email)
    try:
        create_user_supabase().auth.reset_password_for_email(
            email,
            {"redirect_to": redirect_url()},
        )
    except Exception:
        # Keep the response neutral so the screen never reveals whether a user exists.
        pass


def verify_email_token(token_hash: str, token_type: str) -> None:
    if token_type not in {"recovery", "invite"}:
        raise AuthenticationError("Invalid authentication link.")
    try:
        result = create_user_supabase().auth.verify_otp({"token_hash": token_hash, "type": token_type})
    except AuthApiError as exc:
        if exc.code in {"otp_expired", "validation_failed", "bad_jwt"}:
            raise AuthenticationError(
                "This link is no longer valid. Request a new password reset and use the most recent email."
            ) from None
        logging.getLogger(__name__).warning("Auth email link verification rejected (HTTP %s)", exc.status)
        raise AuthenticationError("Could not verify this link. Request a new password reset or contact support.") from None
    except Exception:
        logging.getLogger(__name__).warning("Auth email link verification unavailable")
        raise AuthenticationError("Verification is temporarily unavailable. Try again shortly.") from None
    if not result.session:
        raise AuthenticationError("This link did not start a password session. Request a new password reset.")
    st.session_state.auth_recovery_access_token = result.session.access_token
    st.session_state.auth_recovery_refresh_token = result.session.refresh_token


def update_password(password: str) -> None:
    if len(password) < 10:
        raise AuthenticationError("Password must contain at least 10 characters.")
    access = st.session_state.get("auth_recovery_access_token")
    refresh = st.session_state.get("auth_recovery_refresh_token")
    if not access or not refresh:
        raise AuthenticationError("Open a new recovery or invitation link.")
    client = create_user_supabase()
    try:
        client.auth.set_session(access, refresh)
        client.auth.update_user({"password": password})
    except Exception as exc:
        raise AuthenticationError("The password could not be updated.") from exc
    st.session_state.pop("auth_recovery_access_token", None)
    st.session_state.pop("auth_recovery_refresh_token", None)


def _read_role_modules(hotel_id: str, role: str, *, fail_closed: bool = False) -> frozenset[str] | None:
    try:
        response = (
            get_supabase()
            .table("app_role_permissions")
            .select("module_key,allowed")
            .eq("hotel_id", hotel_id)
            .eq("role", role)
            .execute()
        )
    except Exception:
        if fail_closed:
            raise AuthenticationError("Role permissions unavailable.")
        return None
    if fail_closed and (not isinstance(response.data, list) or any(
            not isinstance(row, dict) or not isinstance(row.get("module_key"), str)
            or type(row.get("allowed")) is not bool for row in response.data)):
        raise AuthenticationError("Role permissions unavailable.")
    rows = list(response.data or [])
    if not rows:
        return None
    return frozenset(
        str(row["module_key"])
        for row in rows
        if bool(row.get("allowed"))
    )


@st.cache_data(ttl=60, show_spinner=False)
def _configured_role_modules(hotel_id: str, role: str) -> frozenset[str] | None:
    return _read_role_modules(hotel_id, role)


def role_permissions(hotel_id: str, role: str, *, fresh: bool = False) -> frozenset[str]:
    if role == "Hotel Admin":
        return MODULE_KEYS
    if role not in CONFIGURABLE_ROLES:
        return frozenset()
    configured = (_read_role_modules(hotel_id, role, fail_closed=True) if fresh
                  else _configured_role_modules(hotel_id, role))
    if configured is not None:
        return configured - ADMIN_ONLY_MODULES
    return frozenset(ROLE_MODULES.get(role, set())) - ADMIN_ONLY_MODULES


def module_allowed(role: str, module_key: str, hotel_id: str = "", *, fresh: bool = False) -> bool:
    if role == "Hotel Admin":
        return True
    if not hotel_id:
        allowed = ROLE_MODULES.get(role, set())
        return allowed is None or module_key in allowed
    return module_key in role_permissions(hotel_id, role, fresh=fresh)


def update_role_permissions(role: str, allowed_modules: set[str]) -> None:
    actor = require_hotel_admin()
    if role not in CONFIGURABLE_ROLES:
        raise AuthenticationError("Hotel Admin permissions are fixed and cannot be reduced.")
    invalid = set(allowed_modules) - MODULE_KEYS
    if invalid:
        raise AuthenticationError("One or more selected permissions are invalid.")
    allowed = set(allowed_modules) - ADMIN_ONLY_MODULES
    now = datetime.now(timezone.utc).isoformat()
    rows = [
        {
            "hotel_id": actor.hotel_id,
            "role": role,
            "module_key": module_key,
            "allowed": module_key in allowed,
            "updated_by": actor.id,
            "updated_at": now,
        }
        for module_key in sorted(MODULE_KEYS - ADMIN_ONLY_MODULES)
    ]
    get_supabase().table("app_role_permissions").upsert(
        rows,
        on_conflict="hotel_id,role,module_key",
    ).execute()
    _configured_role_modules.clear()


def require_hotel_admin() -> AuthenticatedUser:
    user = current_user()
    if not user or user.role != "Hotel Admin":
        raise AuthenticationError("Hotel Admin access is required.")
    return user


def list_users(*, include_invitation_status: bool = False) -> list[dict[str, Any]]:
    actor = require_hotel_admin()
    client = get_supabase()
    result = (
        client.table("app_users").select("*")
        .eq("hotel_id", actor.hotel_id).order("full_name").execute()
    )
    users = list(result.data or [])
    if not include_invitation_status:
        return users

    for index, row in enumerate(users):
        if row["status"] != "Active" or row.get("last_login_at"):
            continue
        state = "Unavailable"
        auth_last_sign_in = None
        try:
            user = client.auth.admin.get_user_by_id(str(row["id"])).user
            if user and str(user.id) == str(row["id"]) and (
                normalize_email(user.email or "") == normalize_email(row["email"])
            ):
                state = _invitation_state(user)
                auth_last_sign_in = user.last_sign_in_at
        except Exception:
            pass
        users[index] = {**row, "invitation_state": state, "auth_last_sign_in": auth_last_sign_in}
    return users


def _invitation_state(user) -> str:
    if user.email_confirmed_at or user.last_sign_in_at:
        return "Accepted"
    return "Pending" if user.invited_at else "Not invited"


def invite_user(email: str, full_name: str, role: str) -> None:
    actor = require_hotel_admin()
    email = validate_company_email(email)
    if role not in ROLES:
        raise AuthenticationError("Invalid role.")
    admin = get_supabase()
    try:
        result = admin.auth.admin.invite_user_by_email(
            email,
            {"redirect_to": redirect_url(), "data": {"full_name": full_name, "role": role, "hotel_id": actor.hotel_id}},
        )
        user_id = str(result.user.id)
        admin.table("app_users").upsert({"id": user_id, "email": email, "full_name": full_name.strip(), "role": role, "status": "Active", "hotel_id": actor.hotel_id}).execute()
    except Exception as exc:
        raise AuthenticationError("The invitation could not be sent. The email may already exist.") from exc



def resend_user_invitation(user_id: str) -> None:
    actor = require_hotel_admin()
    client = get_supabase()
    try:
        profile = (
            client.table("app_users").select("email,status,last_login_at")
            .eq("id", user_id).eq("hotel_id", actor.hotel_id).maybe_single().execute()
        )
        row = profile.data if profile else None
        if not row or row["status"] != "Active" or row.get("last_login_at"):
            raise AuthenticationError("Only active users with a pending invitation can be invited again.")
        email = validate_company_email(row["email"])
        admin = client.auth.admin
        user = admin.get_user_by_id(user_id).user
        if not user or str(user.id) != user_id or normalize_email(user.email or "") != email:
            raise AuthenticationError("The invitation could not be matched to this user.")
        if _invitation_state(user) != "Pending":
            raise AuthenticationError("This invitation is no longer pending. Use Send password reset if needed.")
        admin.invite_user_by_email(email, {"redirect_to": redirect_url()})
    except AuthenticationError:
        raise
    except Exception:
        raise AuthenticationError(
            "The invitation could not be resent. Check the user's invitation status before retrying."
        ) from None


def update_user_profile(user_id: str, role: str, status: str) -> None:
    actor = require_hotel_admin()
    if role not in ROLES or status not in {"Active", "Inactive"}:
        raise AuthenticationError("Invalid user settings.")
    if actor.id == user_id and status != "Active":
        raise AuthenticationError("You cannot deactivate your own account.")
    if actor.id == user_id and role != "Hotel Admin":
        raise AuthenticationError("You cannot remove your own Hotel Admin role.")
    target = (
        get_supabase().table("app_users").select("hotel_id")
        .eq("id", user_id).maybe_single().execute()
    )
    if not target.data or str(target.data["hotel_id"]) != actor.hotel_id:
        raise AuthenticationError("This user does not belong to your hotel.")
    get_supabase().table("app_users").update({"role": role, "status": status}).eq("id", user_id).execute()


def send_user_password_reset(email: str) -> None:
    actor = require_hotel_admin()
    target = (
        get_supabase().table("app_users").select("id")
        .eq("email", normalize_email(email)).eq("hotel_id", actor.hotel_id)
        .maybe_single().execute()
    )
    if not target.data:
        raise AuthenticationError("This user does not belong to your hotel.")
    request_password_reset(email)
