"""Loopback-only entry point. Production app.py remains the renderer."""
from ipaddress import ip_address
from pathlib import Path
import os
import runpy
import sys


def offline_only(event, arguments):
    if event in ("socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyname_ex"):
        address = arguments[0]
    elif event in ("socket.connect", "socket.sendto"):
        destination = arguments[1]
        address = destination[0] if isinstance(destination, tuple) else None
    else:
        return
    if address in (None, "", "localhost"):
        return
    try:
        if ip_address(address.split("%", 1)[0]).is_loopback:
            return
    except (AttributeError, ValueError):
        pass
    raise PermissionError("External network access is disabled in GCP Demo Edition.")


if not getattr(sys, "_gcp_demo_offline", False):
    sys.addaudithook(offline_only)
    sys._gcp_demo_offline = True
    os.environ["STREAMLIT_BROWSER_GATHER_USAGE_STATS"] = "false"
    from demo.adapters import install
    install()

runpy.run_path(str(Path(__file__).with_name("app.py")), run_name="__main__")
