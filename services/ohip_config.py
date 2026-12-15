from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping


class OhipConfigurationError(RuntimeError):
    """Raised when the OHIP connection is not configured safely."""


@dataclass(frozen=True)
class OhipConfig:
    gateway_url: str
    enterprise_id: str
    scope: str
    client_id: str
    client_secret: str
    application_key: str
    hotel_id: str


_SECRET_KEYS = {
    "gateway_url": "OHIP_GATEWAY_URL",
    "enterprise_id": "OHIP_ENTERPRISE_ID",
    "scope": "OHIP_SCOPE",
    "client_id": "OHIP_CLIENT_ID",
    "client_secret": "OHIP_CLIENT_SECRET",
    "application_key": "OHIP_APPLICATION_KEY",
}


def _streamlit_secrets() -> Mapping[str, Any]:
    try:
        import streamlit as st

        # Force the lazy proxy to load inside this try block. GitHub Actions
        # has no secrets.toml because credentials arrive through environment
        # variables, and accessing the proxy later would otherwise crash.
        return dict(st.secrets)
    except Exception:
        return {}


def load_ohip_config(
    client_config: Mapping[str, Any],
    *,
    secrets: Mapping[str, Any] | None = None,
) -> OhipConfig:
    """Load OHIP secrets without placing credentials in versioned config."""
    source = secrets if secrets is not None else _streamlit_secrets()
    values: dict[str, str] = {}
    missing: list[str] = []

    for field, key in _SECRET_KEYS.items():
        value = str(os.getenv(key) or source.get(key) or "").strip()
        if not value:
            missing.append(key)
        values[field] = value

    ohip_settings = client_config.get("ohip") or {}
    reports_settings = client_config.get("reports") or {}
    hotel_id = str(
        ohip_settings.get("hotel_id")
        or reports_settings.get("property_code")
        or ""
    ).strip()
    if not hotel_id:
        missing.append("client.ohip.hotel_id")

    if missing:
        raise OhipConfigurationError(
            "Missing OHIP configuration: " + ", ".join(sorted(missing))
        )

    values["gateway_url"] = values["gateway_url"].rstrip("/")
    return OhipConfig(hotel_id=hotel_id, **values)
