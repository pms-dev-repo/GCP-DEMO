import streamlit as st
from components.signature import signature_pad
from services.front_desk_service import public_request, submit_response
from services.front_desk_documents import build_document


def render(token: str) -> None:
    st.markdown("<style>[data-testid=stSidebar]{display:none}.block-container{max-width:850px}</style>", unsafe_allow_html=True)
    try:
        row = public_request(token)
    except ValueError as exc:
        st.error(str(exc))
        return
    except Exception:
        st.error("We could not load your request. Please try again or contact the Front Desk.")
        return
    registration = row["kind"] == "registration"
    st.title(row["guest"]["hotel_name"])
    st.subheader("Your registration card" if registration else "Your departure folio")
    if row["status"] == "Completed":
        st.success("Thank you. The hotel has received your signed registration card." if registration else "Thank you. The Front Desk has received your departure preference. No payment was processed on this page.")
        return
    st.write(f"Guest: {row['guest']['full_name']}")
    st.caption(f"Arrival: {row['guest']['arrival_date']} · Departure: {row['guest']['departure_date']}")
    if not registration:
        data = row["document"]
        st.caption(f"Statement as of {data['as_of']}. Additional charges may apply.")
        st.dataframe(data["rows"], hide_index=True, use_container_width=True)
        st.metric("Balance for review", f"{data['balance']} {data['currency']}")
        st.download_button("Download my folio", build_document(row), "Guest-folio.pdf", "application/pdf")
    # Canvas stays outside a form so stroke updates are available on submit.
    signature = None
    if registration:
        st.write(row["template_snapshot"]["consent"])
        signature = signature_pad(f"fd_signature_{row['id']}")
    with st.form(f"guest_request_{row['id']}"):
        legal_name = st.text_input("Full legal name")
        response = {"legal_name": legal_name}
        if registration:
            response.update(email=st.text_input("Email", row["guest"]["email"]), phone=st.text_input("Phone"),
                nationality=st.text_input("Nationality"), address=st.text_area("Home address"),
                document_type=st.selectbox("Identity document type", ["Passport", "National ID", "Other"]), document_number=st.text_input("Identity document number"))
            response["consent"] = st.checkbox("I agree to the statement above and confirm this is my signature.")
        else:
            choice = st.radio("How would you like to complete your departure?", ["card_on_file", "front_desk"], index=None,
                format_func=lambda value: f"Authorize the hotel to charge the card on file for {row['document']['balance']} {row['document']['currency']}" if value == "card_on_file" else "I will visit the Front Desk")
            response.update(choice=choice, consent=st.checkbox("I reviewed this folio and confirm my selection. Any change to the amount requires a new approval."))
            st.caption("Do not enter card numbers or security codes. Your selection is sent to the hotel for processing.")
        submitted = st.form_submit_button("Submit signed registration" if registration else "Send my preference", type="primary")
    if submitted:
        try:
            submit_response(token, response, signature or b"")
            st.rerun()
        except ValueError as exc:
            st.error(str(exc))
        except Exception:
            st.error("Your response could not be confirmed. Please retry or contact the Front Desk.")
