import streamlit as st


TOPICS = {
    "Get started": """
1. Sign in with your assigned hotel account.
2. Confirm **Sandy Lane** is selected under **Property** in the left menu.
3. Open a module from the left menu. Available modules and actions depend on your role.
4. On a shared workstation, use **Sign out** in the header when you finish.
""",
    "Dashboard": """
1. Open **Dashboard** to review Sandy Lane’s overview and operational figures.
2. Check the date shown before using the figures for your shift.
3. Open the relevant module for an individual reservation or **Reports** for more detail.
""",
    "Guest Letters": """
Open **Guest Communications → Guest Letters**.

1. Under **Date Filter**, choose a preset or enter arrival and departure date ranges, then choose **Load Guests**.
2. Open **Arrivals** or **Departures**. Find the guest and choose **Open Reservation**.
3. Choose the saved template. Turn on **Preview personalized letter** and check the guest name, stay dates and text.
4. Choose **Generate Letter**. Check the generated version before downloading. If you make a revision, save and review the new version.

#### Prepare letters for several guests

Select individual reservations or use **Select all** in **Arrivals** or **Departures**. Choose a template card and a reservation, then select **Preview PDF**. Edit the recipient addresses as needed and choose **Prepare email batch** for up to five reservations. Verify the attachments and confirm before sending. Use **Prepare combined PDF** for a printable batch of saved letters.
""",
    "Confirmation Letters": """
Open **Guest Communications → Confirmation Letters**.

1. Choose **Confirmation** and select an **Arrival Date**, or choose **Cancellation** and select a **Cancellation Date**.
2. Open the reservation and verify the guest, confirmation number and dates.
3. For a confirmation, choose **Letter Template**. The options include **Sandy Lane Classic**, **Customized Guest Confirmation** and **Sandy Lane Confirmation Letter v2**.
4. Preview the result and choose **Generate Letter**. Review the generated version before downloading or preparing email.
5. When email is available, verify the recipient and attachment, confirm the send and check the email status.

When several reservations are selected, choose a template card and a reservation to preview. You can edit each recipient address before preparing and confirming the email batch.
""",
    "Guest SMS": """
Open **Guest Communications → Guest SMS**.

1. Choose a **Departure date**. Use **Update from OPERA** to refresh departures, phone numbers and SMS eligibility.
2. Review eligibility and select one or more rows in the guest table.
3. Review or edit **SMS content**. Under **Personalized preview**, use **Preview for** to review each message when several guests are selected.
4. For one guest, open **On demand**, confirm the recipient and choose **Send SMS**. For a batch, open **Bulk send**, deselect ineligible guests, verify the count, confirm and send.
5. Review the result before retrying any messages. **Accepted for delivery** means the provider accepted the submission.
""",
    "Guest Folios": """
1. Open **Guest Folios → Issued Folios**.
2. Set **Issued from** and **Issued through** for up to seven consecutive days. Enter a **Folio number** to narrow the results, then choose **Search**.
3. Select the matching row, verify the details and choose **Generate PDF**.
4. Review the document and choose **Download PDF**. If the app flags a reconciliation issue, verify the folio in OPERA before releasing it.

#### Check delivery status

Open **Folio Delivery Tracking**. Use **Filter exact confirmation** and **Delivery status on this page** to find the entry. Verify an uncertain result before repeating delivery.
""",
    "Template Studio": """
1. Open a template from the library or select **New template**.
2. Edit the letter and use **Insert field** to place guest, stay or hotel details at the cursor.
3. Choose **Preloaded text** and select **Insert text** to add a reusable message at the cursor.
4. Select **Preview PDF** to review a sample PDF, then select **Save changes** to keep your edits.
""",
    "Reports": """
Open **Reports** and select a report. Use **All reports** to return to the catalog.

- **Daily Figures** shows in-house, departure, arrival, expected in-house and EXO figures. Check the date shown.
- **Statistics Manager** shows occupancy, room movements, revenue and taxes. Check the period before comparing totals.
- **Room Performance** ranks rooms by room nights and stays. Check the period and measure.
- **Repeat Guest Report** compares new and repeat guest counts and room nights. Choose **Report year** and, where needed, **Comparison year**, then use the download control to export.
""",
    "Administration": """
Confirm **Sandy Lane** is the active property before making changes.

- **Users.** Invite colleagues with their full name, work email and assigned role. Open an existing entry to review or change **Role** and **Status**.
- **Roles & Permissions.** Review the role and module access, save changes and ask the user to verify that the expected modules appear.
""",
    "Troubleshooting": """
- **Missing module.** Confirm the property and ask a hotel administrator to check your access.
- **Missing reservation or folio.** Verify the date, the date type and the reference in OPERA.
- **Send action unavailable.** Check the recipient, eligibility or email address, preview and required confirmation.
- **Uncertain send result.** Record the module, time and status shown. Verify the earlier attempt before retrying.

Share issue details through the approved support channel. Keep guest and payment details out of screenshots and general support messages.
""",
}


@st.dialog("Online Help", width="large")
def render_online_help() -> None:
    st.caption("Sandy Lane GCP User Guide")
    topic = st.selectbox("Choose a topic", tuple(TOPICS), key="gcp_help_topic")
    st.markdown(f"## {topic}\n\n{TOPICS[topic].strip()}")
