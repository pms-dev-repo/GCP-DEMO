from __future__ import annotations

from functools import lru_cache

import streamlit as st
from supabase import Client, create_client
from services.settings import get_setting


class DatabaseConfigurationError(RuntimeError):
    """Raised when Supabase is not configured correctly."""


@lru_cache(maxsize=1)
def get_supabase() -> Client:
    """Return the default GCP-db Supabase client."""
    return _get_supabase_client("SUPABASE_URL", "SUPABASE_SECRET_KEY", "GCP-db")


def create_user_supabase() -> Client:
    """Create an isolated public client for one Streamlit user session."""
    return _get_supabase_client(
        "SUPABASE_URL",
        "SUPABASE_PUBLISHABLE_KEY",
        "GCP Auth",
    )


@lru_cache(maxsize=1)
def get_reports_supabase() -> Client:
    """Return the dedicated OPERA DataHub Supabase client for Reports."""
    return _get_supabase_client(
        "REPORTS_SUPABASE_URL",
        "REPORTS_SUPABASE_SECRET_KEY",
        "OPERA-DATAHUB-EXPRESS",
    )


def _get_supabase_client(url_secret: str, key_secret: str, database_name: str) -> Client:
    """Create a Supabase client from environment or local Streamlit secrets."""
    url = str(get_setting(url_secret) or "").strip()
    key = str(get_setting(key_secret) or "").strip()
    if not url or not key:
        raise DatabaseConfigurationError(
            f"Missing {url_secret} or {key_secret} for {database_name} in environment or Streamlit Secrets."
        )

    return create_client(url, key)
