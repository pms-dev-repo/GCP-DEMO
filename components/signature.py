from pathlib import Path
import base64
import streamlit.components.v1 as components

_signature = components.declare_component("gcp_signature", path=str(Path(__file__).parent / "signature_pad"))


def signature_pad(key: str) -> bytes | None:
    value = _signature(key=key, default=None)
    if not isinstance(value, str) or not value.startswith("data:image/png;base64,") or len(value) > 700000:
        return None
    try:
        return base64.b64decode(value.split(",", 1)[1], validate=True)
    except ValueError:
        return None
