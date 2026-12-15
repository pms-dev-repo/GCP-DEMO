"""Runtime environment settings with the existing local Streamlit fallback."""
from __future__ import annotations

import os
from typing import Any

import streamlit as st
from streamlit.errors import StreamlitSecretNotFoundError


def get_setting(name: str, default: Any = "") -> Any:
    """Environment wins; no secrets.toml is required in hosted environments."""
    value = os.getenv(name)
    if value is not None:
        return value
    try:
        return st.secrets.get(name, default)
    except (StreamlitSecretNotFoundError, FileNotFoundError):
        return default


def get_bool_setting(name: str, default: bool = False) -> bool:
    value = get_setting(name, default)
    if isinstance(value, str):
        return value.strip().lower() in {"true", "1", "yes", "on"}
    return bool(value)
