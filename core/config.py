from pathlib import Path

import streamlit as st

from core.module_registry import MODULES

BASE_DIR = Path(__file__).resolve().parents[1]
PROPERTIES = (
    {"code": "coral_demo", "name": "Coral Bay Resort", "timezone": "America/Barbados"},
    {"code": "harbor_demo", "name": "Harbor House Hotel", "timezone": "America/New_York"},
)


def get_default_client_code():
    return PROPERTIES[0]["code"]


def get_active_client_code():
    return st.session_state.get("active_client_code", get_default_client_code())


def get_clients_for_hotel_id(hotel_id):
    return PROPERTIES if hotel_id == "demo" else ()


def load_client_config(code=None):
    client = next(item for item in PROPERTIES if item["code"] == (code or get_active_client_code()))
    return {"client": client.copy(), "modules": tuple(module.key for module in MODULES)}


def enabled_modules(config):
    return config["modules"]


def module_enabled(key, config):
    return key in enabled_modules(config)
