from __future__ import annotations

from datetime import date
from html import escape
from typing import Any

import streamlit as st

from components.signature import signature_pad
from services.registration_card_service import (
    PRIVACY_CONSENT, MARKETING_CONSENT, mark_card_opened, save_guest_response, RegistrationCardError,
)


def render_guest_registration_form(token: str) -> None:
    if st.button("← Back to Registration Cards", key="registration_back"):
        st.query_params.pop("registration_token", None)
        st.rerun()
    card = mark_card_opened(token)
    if not card:
        st.error("This registration-card link is invalid or has expired.")
        st.stop()

    guest = card.get("guest", {})

    st.markdown(
        """
        <style>
        [data-testid="stSidebar"], [data-testid="stHeader"]{display:none}
        .block-container{max-width:900px;padding-top:1.5rem}
        .rc-header{
            padding:22px 24px;
            border-radius:12px;
            background:#30364C;
            color:white;
            margin-bottom:20px;
        }
        .rc-number{font-size:12px;opacity:.8}
        .rc-title{font-size:24px;font-weight:750;margin-top:4px}
        </style>
        """,
        unsafe_allow_html=True,
    )

    st.markdown(
        f"""
        <div class="rc-header">
            <div class="rc-number">
                Registration Card {escape(str(card["registration_card_number"]))}
            </div>
            <div class="rc-title">Complete your hotel registration</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if card.get("status") == "Signed":
        just_submitted = st.session_state.pop("registration_just_submitted", None) == token
        message = ("Your registration card was submitted successfully." if just_submitted else
                   "Thank you. Your registration card was already completed and signed.")
        st.success(message, icon="✅")
        st.write(f"Completed at: `{card.get('completed_at', '—')}`")
        return

    st.info(
        "Your fictitious reservation details have been prefilled from the demo "
        "reservation system. Use fictitious information to complete the missing fields."
    )

    with st.container(border=True):
        st.subheader("Reservation details")
        col1, col2 = st.columns(2)
        col1.text_input(
            "Guest name",
            value=str(guest.get("full_name") or ""),
            disabled=True,
        )
        col2.text_input(
            "Confirmation number",
            value=str(guest.get("confirmation_number") or ""),
            disabled=True,
        )
        col1.text_input(
            "Arrival",
            value=str(guest.get("arrival_date") or ""),
            disabled=True,
        )
        col2.text_input(
            "Departure",
            value=str(guest.get("departure_date") or ""),
            disabled=True,
        )
        col1.text_input(
            "Room type",
            value=str(guest.get("room_type") or ""),
            disabled=True,
        )
        col2.text_input(
            "Guests",
            value=(
                f"{guest.get('adults', 0)} adult(s), "
                f"{guest.get('children', 0)} child(ren)"
            ),
            disabled=True,
        )

    with st.form("registration_card_guest_form"):
        st.subheader("Personal information")

        col1, col2 = st.columns(2)
        phone = col1.text_input(
            "Mobile phone",
            value=str(guest.get("phone") or ""),
        )
        email = col2.text_input(
            "Email",
            value=str(guest.get("email") or ""),
        )

        document_type = col1.selectbox(
            "Document type",
            ["DNI", "Passport", "Foreign Resident Card", "Other"],
            index=["DNI", "Passport", "Foreign Resident Card", "Other"].index(
                guest.get("document_type") if guest.get("document_type") in ["DNI", "Passport", "Foreign Resident Card", "Other"] else "Other"
            ),
        )
        document_number = col2.text_input(
            "Document number",
            value=str(guest.get("document_number") or ""),
        )

        nationality = col1.text_input(
            "Nationality",
            value=str(guest.get("nationality") or ""),
        )
        birth_date = col2.date_input(
            "Date of birth",
            value=None,
            min_value=date(1900, 1, 1),
            max_value=date.today(),
        )

        address = st.text_input("Home address")
        city_col, country_col = st.columns(2)
        city = city_col.text_input("City")
        country = country_col.text_input("Country of residence")

        occupation = st.text_input("Occupation")
        emergency_contact = st.text_input(
            "Emergency contact name and phone"
        )
        special_requests = st.text_area(
            "Special requests or information for the hotel"
        )

        st.subheader("Consents")
        privacy_consent = st.checkbox(
            (card.get("template_snapshot") or {}).get("consent", PRIVACY_CONSENT),
        )
        marketing_consent = st.checkbox(
            (card.get("template_snapshot") or {}).get("marketing_consent", MARKETING_CONSENT),
        )

        typed_signature = st.text_input(
            "Full legal name",
            help="Enter the same name that will appear in your signature.",
        )

        st.markdown("**Draw your signature below**")
        st.caption(
            "Use your finger or mouse. You may also submit with your typed signature only."
        )

        signature_png = signature_pad(
            f"registration_signature_{card['registration_card_number']}"
        )

        submitted = st.form_submit_button(
            "Submit signed registration card",
            type="primary",
            use_container_width=True,
        )

    if submitted:
        response: dict[str, Any] = {
            "phone": phone.strip(),
            "email": email.strip(),
            "document_type": document_type,
            "document_number": document_number.strip(),
            "nationality": nationality.strip(),
            "birth_date": birth_date.isoformat() if birth_date else "",
            "address": address.strip(),
            "city": city.strip(),
            "country": country.strip(),
            "occupation": occupation.strip(),
            "emergency_contact": emergency_contact.strip(),
            "special_requests": special_requests.strip(),
            "privacy_consent": privacy_consent,
            "marketing_consent": marketing_consent,
            "typed_signature": typed_signature.strip(),
        }

        try:
            with st.spinner("Submitting registration card..."):
                save_guest_response(
                    token=token,
                    response=response,
                    signature_png=signature_png or b"",
                )
        except (ValueError, KeyError, RegistrationCardError) as exc:
            st.error(str(exc))
            return

        st.session_state.registration_just_submitted = token
        st.rerun()
