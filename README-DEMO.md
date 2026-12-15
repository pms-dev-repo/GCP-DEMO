# GCP Demo Edition

GCPHotel runs on http://127.0.0.1:8510. The Dashboard opens directly with a session-scoped Demo Administrator identity.

Start again from this folder with `.\Start-Demo.ps1`. Run checks with `.\.venv\Scripts\python.exe -m pytest -q demo/test_demo.py`.

The baseline is the locally available `pms-dev-repo/gcp-core` `origin/main` commit `f30f4be`. The existing Streamlit screens and theme are reused. Demo wiring selects the existing current Guest Letters, Confirmation Letters, Guest Folios and Daily Planner workflows for GCPHotel.

Reservations, figures and folios are generated from fictitious fixtures. Simulated deliveries, template changes and document versions live in session memory. The registration link uses a temporary token tied to the originating session. A full new session starts with fresh demo data. Temporary artifacts used for document download are held outside the source tree.

The local backend replaces database, mail and SMS clients and blocks external Python network access. Production button labels such as **Update from OPERA** are retained and use fixtures. DOCX generation uses the existing generators. Local PDF conversion handles standard letter layout, paragraphs, styling, images and tables. Complex Word pagination or custom formatting can render differently from production. Modules whose production screens are placeholders retain their existing placeholders.
