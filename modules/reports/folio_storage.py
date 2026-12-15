from base64 import b64decode
from hashlib import sha256
from uuid import uuid4

import pandas as pd
import streamlit as st

from services.demo import today
from services.demo_folios import delivery_history, issued_folios, track_delivery
from services.issued_folio_pdf import build_issued_folio_pdf
from services.template_preview_pdf import render_pdf_pages


def render(property_code):
    st.subheader("Guest Folios")
    section = st.radio("Guest Folios view", ["Issued Folios", "Folio Delivery Tracking"], horizontal=True)
    if section == "Folio Delivery Tracking":
        st.session_state.pop("gf_issued_results", None)
        st.session_state.pop("gf_issued_pdf", None)
        render_delivery_tracking(property_code)
    else:
        render_issued_folios(property_code)


def render_issued_folios(property_code):
    st.markdown("### Issued Folios")
    business_date = today(property_code)
    with st.form("gf_issued_filters"):
        start_col, end_col, number_col = st.columns([1, 1, 1.3])
        start = start_col.date_input("Issued from", value=business_date, format="DD/MM/YYYY")
        end = end_col.date_input("Issued through", value=business_date, format="DD/MM/YYYY")
        folio = number_col.text_input("Folio number", placeholder="All folios").strip()
        submitted = st.form_submit_button("Search", type="primary")
    identity = (property_code, start, end, folio)
    if submitted:
        st.session_state.pop("gf_issued_results", None)
        st.session_state.pop("gf_issued_pdf", None)
        if not 0 <= (end - start).days < 7:
            st.warning("Select up to seven consecutive issue dates.")
            return
        with st.spinner("Searching issued folios…"):
            st.session_state.gf_issued_results = identity, issued_folios(*identity), uuid4().hex
    cached = st.session_state.get("gf_issued_results")
    if not cached or cached[0] != identity:
        return
    _, rows, search_id = cached
    if not rows:
        st.info("No issued folios matched your search.")
        return
    st.caption(f"{len(rows)} issued folios")
    selection = st.dataframe(
        [{"Issue date": row["Issue date"], "Folio number": row["Folio"],
          "Room": row["Room"], "Confirmation number": row["Confirmation number"],
          "Window": row["Window"], "Folio amount": f'{row["Amount"]:,.2f}'} for row in rows],
        hide_index=True, width="stretch", selection_mode="single-row", on_select="rerun",
        key=f"gf_issued_table_{search_id}",
    )
    indices = selection.selection.rows
    index = indices[0] if len(indices) == 1 and 0 <= indices[0] < len(rows) else None
    pdf_key = (identity, search_id, index)
    cached_pdf = st.session_state.get("gf_issued_pdf")
    if cached_pdf and cached_pdf[0] != pdf_key:
        st.session_state.pop("gf_issued_pdf", None)
        cached_pdf = None
    if st.button("Generate PDF", type="primary", disabled=index is None, key="gf_issued_generate") and index is not None:
        row = rows[index]
        with st.spinner("Loading billing detail and preparing the PDF…"):
            data = build_issued_folio_pdf(row)
            pages = [b64decode(page) for page in render_pdf_pages(data)]
            cached_pdf = pdf_key, data, pages
            st.session_state.gf_issued_pdf = cached_pdf
    if not cached_pdf:
        return
    _, pdf, pages = cached_pdf
    row = rows[index]
    if row["diagnostic"]:
        st.warning("This fictitious account could not be fully reconciled. This preview is for review only.")
    with st.container(height=650):
        st.image(pages, width="stretch")
    prefix = "folio-preview" if row["diagnostic"] else "folio"
    filename = f"{prefix}-{row['Folio']}.pdf"
    st.download_button("Download preview PDF" if row["diagnostic"] else "Download PDF",
                       pdf, file_name=filename, mime="application/pdf", on_click="ignore")
    if not row["diagnostic"]:
        _render_issued_email(property_code, row, pdf, filename, search_id)


def _render_issued_email(code, row, pdf, filename, search_id):
    digest = sha256(pdf).hexdigest()
    key = f"gf_issued_email_{search_id}_{row['Folio']}"
    with st.expander("Prepare Email"):
        confirmation = row["Confirmation number"]
        st.caption(f"Confirmation: {confirmation} | Attachment: {filename}")
        state = st.session_state.setdefault(key, {})
        recipient_key = f"{key}_recipient"
        email = row["guest"]["email"]
        if st.button("Refresh Email from Reservation", key=f"{key}_refresh", disabled=bool(state.get("result"))):
            st.session_state[recipient_key] = email
            state.pop("review", None)
        recipient = st.text_input("Recipient Email", value=email, key=recipient_key).strip().lower()
        subject = st.text_input("Subject", value=f"Your Sandy Lane folio · {confirmation}", key=f"{key}_subject").strip()
        valid = recipient.count("@") == 1 and recipient.endswith("@example.invalid") and bool(subject)
        review = (recipient, subject, digest) if valid else None
        if not valid:
            st.caption("Enter a fictitious @example.invalid recipient and a subject to prepare delivery.")
        if state.get("review") != review:
            state.pop("review", None)
        if state.get("result"):
            st.info(state["result"])
        if st.button("Prepare for Final Confirmation", key=f"{key}_prepare",
                     disabled=review is None or bool(state.get("result"))):
            state["review"] = review
        if review is None or state.get("review") != review:
            return
        st.info(f"To: {recipient} | Subject: {subject} | Attachment: {filename}")
        if st.button("Send Email Now", key=f"{key}_send"):
            track_delivery(code, row, recipient, subject)
            state.pop("review", None)
            state["result"] = "Email delivery simulated and recorded."
            st.rerun()


def render_delivery_tracking(property_code):
    confirmation = st.text_input("Filter exact confirmation").strip()
    recipient = st.text_input("Filter exact recipient").strip()
    page = st.number_input("History page", min_value=1, value=1, step=1)
    status = st.selectbox("Delivery status on this page", ["All", "Sending", "Sent", "Failed", "Uncertain"])
    rows = delivery_history(property_code, page, confirmation, recipient, status)
    st.caption("100 attempts per page, newest first. Sent indicates a simulated delivery.")
    fields = ("Status", "Confirmation", "Folio", "Window", "Type", "Recipient", "Timestamp", "Actor")
    st.dataframe(pd.DataFrame(rows, columns=fields), hide_index=True)
    for row in rows:
        with st.expander(f'{row["Confirmation"]} | {row["Timestamp"]}'):
            st.dataframe(row["events"], hide_index=True)
