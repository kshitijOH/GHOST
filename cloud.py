"""Streamlit Community Cloud entry point. Local development uses app.py."""

import logging

import streamlit as st

from ghost.hosting import settings_failures

st.set_option("client.showErrorDetails", "none")
failures = list(settings_failures())
for option, required in (("server.enableStaticServing", False),
                         ("server.enableXsrfProtection", True),
                         ("server.enableCORS", True)):
    if st.get_option(option) is not required:
        failures.append(f"{option}:expected_{required}")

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
    logging.getLogger("ghost.hosting").error("GHOST startup blocked | %s", " ".join(failures))
    st.error("Hosted workspace unavailable. Ask the operator to check deployment settings.")
    st.stop()

st.navigation([st.Page("app.py", default=True)], position="hidden").run()
