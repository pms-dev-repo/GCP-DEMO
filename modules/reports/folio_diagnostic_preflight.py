"""Explicit local diagnostic inside the authenticated Guest Folios workspace."""
from services.folio_diagnostic_session import session_readiness


def render(property_code):
    import streamlit as st

    st.caption("Diagnóstico OHIP: comprobar sesión existente. Sin llamadas remotas.")
    if not st.button("Comprobar sesión para diagnóstico de historial", key="folio_history_preflight"):
        return
    try:
        result = session_readiness(property_code)
    except Exception:
        st.info("NO-GO: autorización local ausente/caducada o scope incompatible. Se conserva el lector existente; 0 llamadas OHIP.")
        return
    if result.get("reader") == "unavailable":
        st.info("GO local: autorización GCP vigente. Lector OHIP no disponible; target y sesión remota sin verificar. Historial y MEDCFG bloqueados; 0 llamadas OHIP.")
        return
    st.info("GO local: contexto autorizado, hotel/scope y permisos coincidentes. Historial pendiente de contrato y permisos; 0 llamadas OHIP. MEDCFG bloqueado.")
