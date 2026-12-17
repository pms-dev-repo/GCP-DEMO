import socket
import unittest
from io import BytesIO
from ipaddress import ip_address
from pathlib import Path
from unittest.mock import patch

from docx import Document
from openpyxl import load_workbook
from streamlit.testing.v1 import AppTest

from core.module_registry import MODULES
from modules.guest_transportation.daily_planner_excel import build_daily_planner_excel
from services.demo import figures, reservations, today
from services.demo_folios import issued_folios
from services.demo_documents import build_docx, build_pdf
from services.issued_folio_pdf import build_issued_folio_pdf


class DemoTest(unittest.TestCase):
    def setUp(self):
        app_path = Path(__file__).resolve().parents[1] / "app.py"
        self.app = AppTest.from_file(str(app_path), default_timeout=15).run()
        self.assert_clean()
        self.assertFalse(any(b.label=="Sign in" for b in self.app.button))

    def assert_clean(self):
        self.assertEqual(list(self.app.exception), [])
        self.assertEqual([item.value for item in self.app.error], [])

    def open(self, page):
        self.app.button(key=f"sidebar_{page}").click().run()
        self.assert_clean()

    def click(self, label):
        next(button for button in self.app.button if button.label == label).click().run()
        self.assert_clean()

    def test_all_pages_and_reports_with_network_blocked(self):
        attempted = []

        def local_only(connect):
            def checked(sock, address):
                if sock.family in (socket.AF_INET, socket.AF_INET6) and not ip_address(address[0]).is_loopback:
                    attempted.append(address)
                    raise AssertionError("Outbound network access")
                return connect(sock, address)
            return checked

        with patch.object(socket.socket, "connect", local_only(socket.socket.connect)), \
             patch.object(socket.socket, "connect_ex", local_only(socket.socket.connect_ex)):
            for module in MODULES:
                with self.subTest(page=module.key):
                    self.open(module.key)
            self.open("reports")
            for key in ("open_repeat_guest_report", "open_daily_figures", "open_statistics_manager",
                        "open_room_performance", "open_guest_folios"):
                self.app.button(key=key).click().run()
                self.assert_clean()
                self.app.button(key="reports_back_to_catalog").click().run()
        self.assertEqual(attempted, [])

    def test_template_letter_email_and_property_isolation(self):
        self.open("templates")
        request = {"nonce": "test-save", "action": "save", "template_id": "arrival", "version": 1,
                   "values": {"name": "Arrival Letter", "category": "Arrival", "status": "Active",
                              "subject": "Welcome", "content": "Welcome, {{guest_name}}."}}
        with patch("modules.templates.page._editor", return_value=request):
            self.app.run()
            self.assert_clean()
        self.open("communications")
        self.app.button(key="quick_filter_Today").click().run()
        self.app.button(key="select_Arrivals_coral_demo-1-arrivals").click().run()
        self.app.button(key="generate_arrival").click().run()
        self.app.button(key="generate_pdf_arrival").click().run()
        self.app.button(key="send_arrival").click().run()
        self.assert_clean()
        self.open("history")
        history = self.app.dataframe[0].value
        self.assertEqual(history.loc[0, "Detail"], "Welcome, Amelia Rowan.")
        self.assertEqual(history.loc[0, "Status"], "Simulated")
        self.app.selectbox(key="hotel_selector").select("harbor_demo").run()
        self.assertEqual(self.app.session_state.active_page, "dashboard")
        self.open("history")
        self.assertFalse(self.app.dataframe)
        self.app.selectbox(key="hotel_selector").select("coral_demo").run()
        self.open("history")
        self.assertEqual(len(self.app.dataframe[0].value), 3)

    def test_registration_and_transport_notes(self):
        self.open("registration_cards")
        self.click("1. Generate Registration Card")
        self.click("2. Send Form by Email")
        self.click("3. Open Guest Form")
        next(field for field in self.app.text_input if field.label == "Full legal name").set_value("Amelia Rowan")
        next(box for box in self.app.checkbox if box.label.startswith("I authorize")).check()
        self.click("Submit signed registration card")
        self.click("← Back to Registration Cards")
        self.assertEqual(self.app.metric[1].value, "Signed")
        self.open("guest_transportation")
        self.app.toggle(key="original_planner").set_value(True).run()
        self.app.text_area[0].set_value("Demo pickup at main entrance.")
        self.click("Save operational notes")
        self.assertEqual(self.app.text_area[0].value, "Demo pickup at main entrance.")
        self.click("Prepare Daily Planner Excel")
        self.app.radio[0].set_value("History").run()
        self.assert_clean()
        self.open("history")
        actions = set(self.app.dataframe[0].value["Action"])
        self.assertEqual(actions, {"Registration invitation", "Registration completed"})

    def test_sandy_lane_confirmation_and_issued_folio_views(self):
        self.assertNotIn("flight_center", {module.key for module in MODULES})
        self.open("confirmation_letters")
        self.app.button(key="quick_filter_Today").click().run()
        self.app.button(key="select_Arrivals_coral_demo-1-arrivals").click().run()
        self.app.selectbox(key="sandy_lane_confirmation_template").select("v2").run()
        self.click("Generate Letter")
        self.click("Generate PDF preview")
        next(box for box in self.app.checkbox if box.label.startswith("I reviewed")).check().run()
        self.click("Send email")
        self.assertTrue(any("Email preview recorded · Not sent" in item.value for item in self.app.success))
        self.open("guest_folios")
        self.click("Search")
        self.assertEqual(len(self.app.dataframe[0].value), 2)
        self.app.radio[0].set_value("Folio Delivery Tracking").run()
        self.assert_clean()
        self.assertIn("Recipient", self.app.dataframe[0].value.columns)

    def test_exports_and_fictitious_fixture(self):
        code = "coral_demo"
        day = today(code)
        sample = reservations(code)[0]
        self.assertTrue(sample["email"].endswith("@example.invalid"))
        self.assertTrue(build_pdf("Demo", ["Test"]).startswith(b"%PDF-"))
        for folio in issued_folios(code, day, day):
            self.assertTrue(build_issued_folio_pdf(folio).startswith(b"%PDF-"))
        self.assertEqual(Document(BytesIO(build_docx("Demo", ["Test"]))).paragraphs[-1].text, "Test")
        workbook = load_workbook(BytesIO(build_daily_planner_excel(day, figures(code), [], [], [])))
        self.assertEqual(workbook.sheetnames, ["Figures", "Arrivals", "Departures", "Celebrations"])


if __name__ == "__main__":
    unittest.main()


class PublicDocumentBranding(unittest.TestCase):
    def test_confirmation_templates(self):
        from modules.confirmation_letters.page import CONFIRMATION_TEMPLATES, _sandy_lane_document
        from services.demo_documents import build_sandy_lane_letter_pdf
        from zipfile import ZipFile
        import pypdfium2 as pdfium

        guest = reservations("coral_demo")[0]
        for variant in CONFIRMATION_TEMPLATES:
            name, body, docx = _sandy_lane_document(guest, "confirmation", variant)
            with ZipFile(BytesIO(docx)) as archive:
                xml = archive.read("word/document.xml").decode()
            pdf = pdfium.PdfDocument(build_sandy_lane_letter_pdf(name,body,variant))
            text = "".join(page.get_textpage().get_text_range() for page in pdf)
            for output in (body,xml,text):
                self.assertIn("GCP Hotel",output)
                self.assertNotRegex(output.lower(),r"sandy[ _-]?lane|barbados")
