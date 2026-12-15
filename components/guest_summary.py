from __future__ import annotations

from typing import Any

import streamlit as st

from components.status import status_badge
from utils.state import get_status


def render_guest_summary(guest: dict[str, Any]) -> None:
    stay = guest.get("stay") or {}
    st.markdown(
        f"""
        <div class="summary-card">
          <div style="display:flex;justify-content:space-between;align-items:flex-start">
            <div>
              <div class="summary-title">👤 {guest.get('full_name') or '—'}</div>
              <div class="summary-subtitle">Room {guest.get('room') or '—'} · ⭐ {guest.get('vip_level') or '—'}</div>
            </div>
            <div>{status_badge(get_status(guest))}</div>
          </div>
          <div class="mini-grid">
            <div class="mini-card"><div class="mini-label">Arrival</div><div class="mini-value">{stay.get('arrival_date') if stay.get('arrival_date') is not None else '—'}</div></div>
            <div class="mini-card"><div class="mini-label">Departure</div><div class="mini-value">{stay.get('departure_date') if stay.get('departure_date') is not None else '—'}</div></div>
            <div class="mini-card"><div class="mini-label">Nights</div><div class="mini-value">{stay.get('nights') if stay.get('nights') is not None else '—'}</div></div>
            <div class="mini-card"><div class="mini-label">Guests</div><div class="mini-value">{stay.get('adults') if stay.get('adults') is not None else '—'} Adults · {stay.get('children') if stay.get('children') is not None else '—'} Child</div></div>
          </div>
        </div>
        """,
        unsafe_allow_html=True,
    )
