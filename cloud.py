"""Streamlit Community Cloud entry point. Local development uses app.py."""

import logging
import re

import streamlit as st

from ghost.hosting import settings_failures

st.set_option("client.showErrorDetails", "none")
failures = list(settings_failures())
if st.get_option("server.enableStaticServing") is not False:
    failures.append("server.enableStaticServing:expected_False")


def check_protections() -> None:
    # Use the same predicates as the pinned Streamlit server. Community Cloud
    # overrides the raw XSRF flag, but the server also supports [auth].
    from streamlit.web.server import server_util

    if (st.get_option("server.enableCORS") is not True
            or server_util.allow_all_cross_origin_requests() is not False):
        failures.append("server.enableCORS:expected_True")
    if server_util.is_xsrf_enabled() is not True:
        failures.append("server.enableXsrfProtection:expected_True")
    elif st.get_option("server.enableXsrfProtection") is not True:
        secret = st.secrets.get("auth", {}).get("cookie_secret")
        if (not isinstance(secret, str) or not re.fullmatch(r"[0-9a-f]{64}", secret)
                or server_util.get_cookie_secret() != secret):
            failures.append("auth.cookie_secret:invalid")


try:
    check_protections()
except Exception:
    failures.append("server.protections:unconfirmed")

if failures:
    if any(reason.endswith(":missing_or_blank") for reason in failures):
        # Probe only known missing names. Never dump secrets, file paths or parser errors.
        try:
            for reason in failures.copy():
                key, code = reason.split(":")
                if code == "missing_or_blank":
                    status = "root_present" if key in st.secrets else "root_absent"
                    failures.append(f"{key}:{status}")
        except Exception:
            failures.append("secrets:unavailable")
    for reason in failures:
        logging.getLogger("ghost.hosting").error("GHOST startup blocked | %s", reason)
    st.error("Hosted workspace unavailable. Ask the operator to check deployment settings.")
    st.stop()

st.navigation([st.Page("app.py", default=True)], position="hidden").run()
