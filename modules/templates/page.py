from base64 import b64encode
from pathlib import Path

import streamlit as st
import streamlit.components.v1 as components
from httpx import HTTPError
from postgrest.exceptions import APIError

from core.config import ConfigurationError, load_client_config
from services.database import DatabaseConfigurationError
from services.guest_letter_branding import LOGO
from services.template_preview_pdf import build_template_preview_pdf, render_pdf_pages
from services.template_service import (
    SUPPORTED_FIELDS, TEMPLATE_FIELDS, list_templates, preview_values, save_template, staff_scope,
)


STORAGE_ERRORS = (DatabaseConfigurationError, HTTPError, APIError, RuntimeError)
DEFAULT_BODY = "Dear {{guest_name}},\n\nWelcome to {{hotel_name}}.\n\nKind regards,\nFront Desk"
PRELOADED_TEXTS = (
    ("welcome", "Welcome", "Dear {{guest_name}},\n\nWelcome to {{hotel_name}}. We are delighted to have you with us."),
    ("arrival", "Arrival details", "We look forward to welcoming you on {{arrival_date}}. Your confirmation number is {{confirmation_number}}."),
    ("departure", "Departure reminder", "Your departure date is {{departure_date}}. Please contact Front Desk if we can help with your departure arrangements."),
    ("thanks", "Thank you", "Thank you for staying with us at {{hotel_name}}. We hope to welcome you back soon."),
    ("closing", "Front Desk closing", "Kind regards,\nFront Desk"),
)
_editor = components.declare_component(
    "gcp_template_studio",
    path=str(Path(__file__).resolve().parents[2] / "components" / "template_studio"),
)


def _save(request, templates):
    template_id = request.get("template_id")
    version = request.get("version")
    values = request.get("values")
    if not isinstance(values, dict) or type(version) is not int:
        raise ValueError("Invalid save request.")
    current = None
    if template_id is not None:
        current = next((row for row in templates if row["id"] == template_id), None)
        if not current or current["version"] != version:
            raise ValueError("This template changed in another session. Reopen it before saving.")
        values = {**values, "language": current.get("language") or "English"}
    else:
        values = {**values, "language": "English"}
    if not values.get("formatting") and not (current or {}).get("formatting"):
        values.pop("formatting", None)
    return save_template(values, template_id, version)


def render() -> None:
    st.title("Template Studio")
    try:
        client, actor = staff_scope("templates")
        config = load_client_config(client)
        templates = list_templates()
    except PermissionError as exc:
        st.error(str(exc))
        return
    except ConfigurationError:
        st.error("The active property configuration could not be loaded.")
        return
    except STORAGE_ERRORS:
        st.error("Templates could not be loaded. Please try again or contact your administrator.")
        return

    property_name = str(config.get("client", {}).get("name") or client)
    st.caption(property_name)
    key = f"template_studio_{client}_{actor}"
    result_key = key + "_result"
    result = st.session_state.get(result_key, {})
    request = _editor(
        templates=[
            {field: row.get(field) for field in (
                "id", "name", "category", "status", "subject", "content", "version", "formatting",
            )}
            for row in templates
        ],
        fields=TEMPLATE_FIELDS,
        supported=sorted(SUPPORTED_FIELDS),
        sample=preview_values(property_name),
        logo=f"data:image/png;base64,{b64encode(LOGO.read_bytes()).decode('ascii')}" if client == "sandy_lane" else None,
        default_body=DEFAULT_BODY,
        preloaded_texts=PRELOADED_TEXTS,
        result=result,
        key=key,
    )
    if not isinstance(request, dict) or not request.get("nonce") or request["nonce"] == result.get("nonce"):
        return
    response = {"nonce": request["nonce"]}
    action = request.get("action", "save")
    try:
        if action == "pdf":
            values = request.get("values")
            if not isinstance(values, dict):
                raise ValueError("Invalid PDF preview request.")
            sample = preview_values(property_name)
            if request.get("scenario") == "missing":
                sample.pop("room_number")
                sample.pop("room_type")
            pdf = build_template_preview_pdf(values, sample, sandy_lane=client == "sandy_lane")
            response["pdf"] = b64encode(pdf).decode("ascii")
            response["pdf_pages"] = render_pdf_pages(pdf)
        elif action == "save":
            response["id"] = str(_save(request, templates)["id"])
        else:
            raise ValueError("Unrecognized Studio action.")
    except (PermissionError, ValueError) as exc:
        response["error"] = str(exc)
    except STORAGE_ERRORS + (OSError,):
        if action == "pdf":
            response["error"] = ("The pages could not be displayed. You can still download the PDF."
                                 if response.get("pdf") else "The PDF preview could not be generated.")
        else:
            response["error"] = "The template could not be saved. Your changes are still here."
    st.session_state[result_key] = response
    st.rerun()
