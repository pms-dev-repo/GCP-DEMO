import unittest
from pathlib import Path
from streamlit.testing.v1 import AppTest

class DemoTests(unittest.TestCase):
    def test_all_modules_load_with_existing_navigation(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "demo_app.py"), default_timeout=40).run()
        self.assertFalse(app.exception)
        self.assertEqual(app.session_state["active_page"], "dashboard")
        self.assertFalse(any(button.label in {"Sign in", "Sign out"} for button in app.button))
        self.assertEqual(app.session_state["auth_user"].hotel_id, "GCPHOTEL")
        page_names = (
            "dashboard", "communications", "confirmation_letters", "guest_sms",
            "guest_folios", "templates", "registration_cards", "guest_transportation",
            "flight_center", "reports", "administration", "checkout", "history", "settings", "about",
        )
        for page in page_names:
            with self.subTest(page=page):
                app.session_state["active_page"] = page
                app.run()
                self.assertEqual(app.session_state["active_page"], page)
                self.assertFalse(app.exception)
                self.assertFalse(app.error, [e.value for e in app.error])
        second_session = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "demo_app.py"), default_timeout=20).run()
        self.assertEqual(second_session.session_state["active_page"], "dashboard")
        self.assertIsNot(second_session.session_state["_demo_repository"],
                         app.session_state["_demo_repository"])

    def test_registration_card_guest_and_staff_sessions(self):
        from io import BytesIO
        from pypdf import PdfReader

        entrypoint = Path(__file__).resolve().parents[1] / "demo_app.py"
        staff = AppTest.from_file(entrypoint, default_timeout=30).run()
        staff.button(key="sidebar_registration_cards").click().run()
        next(b for b in staff.button if b.label.startswith("1. Generate")).click().run()
        self.assertFalse(staff.exception)
        repo = staff.session_state["_demo_repository"]
        card, = repo.rows["registration_cards"]
        self.assertEqual(card["status"], "Generated")
        next(b for b in staff.button if b.label.startswith("2. Send")).click().run()
        self.assertEqual(card["status"], "Sent")
        self.assertEqual(repo.outbox[-1]["link"], card["public_url"])

        guest = AppTest.from_file(entrypoint, default_timeout=20)
        guest.query_params["registration_token"] = card["token"]
        guest.run()
        self.assertFalse(guest.exception, [e.message for e in guest.exception])
        self.assertNotIn("auth_user", guest.session_state)
        self.assertEqual(card["status"], "Opened")
        next(b for b in staff.button if b.label.startswith("2. Send")).click().run()
        self.assertEqual(card["status"], "Opened")
        next(field for field in guest.text_input if field.label == "Full legal name").set_value("Mira Demo")
        submit = next(b for b in guest.button if b.label == "Submit signed registration card")
        submit.click().run()
        self.assertTrue(guest.error)
        self.assertEqual(card["status"], "Opened")
        guest.checkbox[0].set_value(True)
        next(b for b in guest.button if b.label == "Submit signed registration card").click().run()
        self.assertFalse(guest.exception, [e.message for e in guest.exception])
        self.assertFalse(guest.error, [e.value for e in guest.error])
        self.assertEqual(card["status"], "Signed")
        document = card["final_document"]
        self.assertEqual(document["status"], "Stored")
        data = repo.from_(document["bucket"]).download(document["path"])
        self.assertIn("Mira Demo", "".join(page.extract_text() for page in PdfReader(BytesIO(data)).pages))
        staff.button(key="registration_refresh").click().run()
        self.assertEqual(staff.get("download_button")[0].proto.label, "Download final PDF")

    def test_offline_workflows(self):
        # Exercise the service adapters in their own session.
        source = """
from datetime import date
from hashlib import sha256
from io import BytesIO
from zipfile import ZipFile
from docx import Document
from pypdf import PdfReader
from demo.adapters import ensure_staff_session, folio_access, folio_pdf, install, planner_excel
from demo.fixtures import HOTEL, day_rows
from demo.memory import session_store
from streamlit import session_state

import sys
if not getattr(sys, "_gcp_demo_offline", False):
    install()
    sys._gcp_demo_offline = True
ensure_staff_session()
session_state.active_client_code = HOTEL

from services.guest_letter_service import generate_guest_letter, render_guest_letter_docx
from services.guest_letter_versions import save_letter_version, load_letter_versions
from services.guest_letter_pdf import render_letter_pdf
from services.guest_sms_service import load_sms_departures, send_recipient_message
from services.guest_folio_delivery import DeliveryRepository, send_tracked
from services.issued_folios import load_saved_issued_folios
from services.registration_card_service import create_or_get_registration_card
from services.template_service import list_templates, save_template

guest = day_rows()[0]
template = list_templates()[0]
updated = save_template(template, template["id"], expected_version=1)
assert updated["version"] == 2
letter = generate_guest_letter(guest, template["id"], expected_template_version=2)
docx = render_guest_letter_docx(letter)
assert guest["full_name"] in "\\n".join(p.text for p in Document(BytesIO(docx)).paragraphs)
assert save_letter_version(guest, template["id"], docx, expected_version=0, template_version=2) == 1
assert load_letter_versions(guest, template["id"])[1] == docx
assert len(PdfReader(BytesIO(render_letter_pdf(docx))).pages) > 0

client = session_store()
sms_guest = load_sms_departures(HOTEL, date.today())[0]
sent = send_recipient_message(client_code=HOTEL, guest=sms_guest, body="Demo-only SMS",
                              send_mode="on_demand", sent_by="demo")
assert sent["status"] == "accepted" and client.outbox[-1]["channel"] == "sms"

rows = load_saved_issued_folios(client, HOTEL, date.today(), date.today())
config, context = folio_access(HOTEL)
pdf, contact = folio_pdf(rows[0], context, config)
assert "XXXXXXXX0101" in PdfReader(BytesIO(pdf)).pages[0].extract_text()
payload = {"id": "demo-delivery", "hotel_id": HOTEL, "actor": context.subject_id,
           "recipient": contact["email"], "attachment_sha256": sha256(pdf).hexdigest()}
repo = DeliveryRepository(client, lambda: context, context)
result = send_tracked(repo, payload, contact["email"], "Demo folio", pdf, "folio.pdf")
assert result.startswith("Sent") and client.outbox[-1]["channel"] == "email"
assert repo.browse()[0]["gf_delivery_events"][-1]["event"] == "sent"

card = create_or_get_registration_card(guest)
assert card["public_url"].startswith("http://127.0.0.1:8510/")
assert card["status"] == "Generated"
with ZipFile(BytesIO(planner_excel(HOTEL, date.today()))) as workbook:
    assert "xl/worksheets/sheet1.xml" in workbook.namelist()
"""
        app = AppTest.from_string(source, default_timeout=60).run()
        self.assertFalse(app.exception, [e.message for e in app.exception])


if __name__ == "__main__":
    unittest.main()
