from base64 import b64decode
from html import escape

import streamlit as st

from components.guest_summary import render_guest_summary
from core.config import load_client_config
from services.demo import record, store
from services.demo_documents import build_docx, build_pdf
from services.template_preview_pdf import render_pdf_pages
from services.template_service import active_letter_template, preview_values, render_template
from utils.state import add_activity, get_selected_guest_ids


def preview(kind, guest):
    values = preview_values(load_client_config()["client"]["name"])
    values.update(
        guest_first_name=guest["first_name"], guest_last_name=guest["full_name"].split(maxsplit=1)[-1],
        guest_name=guest["full_name"], guest_full_name=guest["full_name"], full_name=guest["full_name"],
        confirmation_number=guest["confirmation_number"], room_number=guest["room"],
        email=guest["email"], arrival_date=guest["stay"]["arrival_date"],
        departure_date=guest["stay"]["departure_date"],
    )
    return render_template(active_letter_template(kind), values, strict=False)


def render_letter_document(kind, guest):
    key = kind.lower()
    guest_id = guest["id"]
    title = f"{kind} Letter"
    render_guest_summary(guest)
    versions = store().setdefault("letter_versions", {}).setdefault((kind, guest_id), [])
    pdfs = store().setdefault("letter_pdfs", {})
    content_col, action_col = st.columns([0.62, 0.38], gap="large")

    with action_col, st.container(border=True):
        st.markdown('<span class="workflow-card-marker"></span>'
                    '<div class="panel-title workflow-title">Workflow</div>', unsafe_allow_html=True)
        if st.button("✨ Generate Document", key=f"generate_{key}", type="primary", width="stretch"):
            versions.append(preview(kind, guest))
            st.session_state.generated_documents[guest_id] = True
            record("Generated letter", guest["full_name"], title)
            add_activity(guest_id, "Word document generated.")
        version = st.selectbox("Document version", range(len(versions), 0, -1),
                               key=f"version_{key}_{guest_id}") if versions else None
        document = versions[version - 1] if version else ""
        pdf_key = (kind, guest_id, version)
        if version:
            st.download_button("Download DOCX", build_docx(title, [document]),
                               f"{key}.docx", key=f"docx_{key}", width="stretch")
            if st.button("📄 Generate & Preview PDF", key=f"generate_pdf_{key}", width="stretch"):
                pdf = build_pdf(title, [document])
                pdfs[pdf_key] = (pdf, [b64decode(page) for page in render_pdf_pages(pdf)])
                add_activity(guest_id, "Final PDF generated.")
        if pdf_key in pdfs:
            st.download_button("⬇ Download Final PDF", pdfs[pdf_key][0], f"{key}.pdf",
                               key=f"pdf_{key}", mime="application/pdf", width="stretch")
        if st.button("📧 Record email preview", key=f"send_{key}", width="stretch",
                     disabled=pdf_key not in pdfs or not guest.get("email")):
            st.session_state.email_sent[guest_id] = True
            record("Email", guest["email"], document)
            add_activity(guest_id, "Email preview recorded.")
            st.success("Preview recorded. No email was sent.")

    with content_col:
        rows = (("Template", title), ("Language", "English"), ("Output", "Microsoft Word (.docx)"),
                ("Email", guest.get("email") or "Missing email"),
                ("Confirmation", guest["confirmation_number"]),
                ("File", f"{key}.docx" if version else "Not generated"))
        metadata = "".join(
            f'<div class="document-row"><span>{escape(label)}</span><span>{escape(value)}</span></div>'
            for label, value in rows
        )
        st.markdown(f'<div class="document-card"><div class="panel-title">Document</div>{metadata}</div>',
                    unsafe_allow_html=True)
        if pdf_key in pdfs:
            st.image(pdfs[pdf_key][1], width="stretch")
        elif version:
            st.markdown(f'<div class="preview-box"><div class="paper">{escape(document)}</div></div>',
                        unsafe_allow_html=True)
        else:
            st.markdown(
                '<div class="preview-box" style="display:grid;place-items:center;color:#6b7280">'
                '<div style="text-align:center"><div style="font-size:32px">📄</div>'
                'No document generated yet.</div></div>', unsafe_allow_html=True,
            )

    with action_col:
        st.markdown("#### Activity")
        for event in st.session_state.activity.get(guest_id, []):
            st.caption(f"{event['time']} · {event['message']}")


def render_guest_letter_workspace(guests):
    selected_ids = get_selected_guest_ids()
    if len(selected_ids) > 1:
        selected = [guest for guest in guests if guest["id"] in selected_ids]
        st.markdown("### Bulk Communication")
        st.dataframe([{"Guest": guest["full_name"], "Room": guest["room"],
                       "Confirmation": guest["confirmation_number"], "Movement": guest["movement"]}
                      for guest in selected], hide_index=True)
        if st.button("Record batch preview", key="send_batch_letters"):
            for guest in selected:
                kind = "Arrival" if guest["movement"] == "Arrivals" else "Departure"
                st.session_state.email_sent[guest["id"]] = True
                record("Batch email", guest["email"], preview(kind, guest))
            st.success(f"{len(selected)} previews recorded. No emails were sent.")
        return
    guest_id = st.session_state.selected_guest_id
    guest = next(item for item in guests if item["id"] == guest_id)
    render_letter_document("Arrival" if guest["movement"] == "Arrivals" else "Departure", guest)


def render_history():
    st.title("Document History")
    dispatch = store().get("dispatch", {}).get("model")
    history = list(store().get("history", []))
    if dispatch:
        history.extend({
            "Time": item["Time"], "Action": f"Transportation {item['Channel']} · {item['ID']}",
            "Recipient": item["Recipient"], "Detail": item["Message"], "Status": item["Result"],
        } for item in dispatch.messages)
    if history:
        st.dataframe(history, width="stretch", hide_index=True)
    else:
        st.info("Generated documents and communication previews will appear here.")
