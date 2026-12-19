"""Streamlit Community Cloud entry point. Local development uses app.py."""

import streamlit as st

from ghost.hosting import ready

st.set_option("client.showErrorDetails", "none")
if (not ready() or st.get_option("server.enableStaticServing")
        or not st.get_option("server.enableXsrfProtection")
        or not st.get_option("server.enableCORS")):
    st.error("Hosted workspace unavailable. Ask the operator to check deployment settings.")
    st.stop()

st.navigation([st.Page("app.py", default=True)], position="hidden").run()
