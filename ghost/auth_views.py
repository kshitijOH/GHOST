"""Streamlit sign-in gate. Callbacks run before the next page render."""

import streamlit as st

from ghost.workspace_ui import brand
from ghost.hosting import hosted
from ghost.auth import AuthSession, configured
from ghost.dashboard import DashboardSession
from ghost.memory.backend import approved_writer


def _clear_dashboard() -> None:
    session = st.session_state.pop("ghost_session", None)
    if session is not None:
        session.clear()
    for name in ("employee", "objective", "auth_email", "auth_password"):
        st.session_state.pop(name, None)


def _authenticate(register: bool) -> None:
    if "ghost_auth" in st.session_state:
        return
    auth = AuthSession()
    email = st.session_state.pop("auth_email", "")
    password = st.session_state.pop("auth_password", "")
    auth.authenticate(email, password, register=register)
    st.session_state.ghost_auth = auth


def logout() -> None:
    st.query_params.pop("request", None)
    auth = st.session_state.pop("ghost_auth", None)
    if auth:
        auth.logout()
        st.session_state.auth_notice = auth.message
    _clear_dashboard()


def require_session() -> DashboardSession:
    auth = st.session_state.get("ghost_auth")
    session = st.session_state.get("ghost_session")
    if auth and session is None:
        if "provider_budgets" not in st.session_state:
            st.session_state.provider_budgets = DashboardSession.new_budgets()
        try:
            session = DashboardSession(
                auth, st.session_state.provider_budgets, writer=approved_writer(),
                request_refs=tuple(st.query_params.get_all("request")),
            )
        except PermissionError:
            pass  # Render the safe authentication notice below.
        else:
            st.session_state.ghost_session = session
            return session
    if auth and session is not None and session.belongs_to(auth, auth.verify()):
        return session

    if auth:
        auth.invalidate()
    _clear_dashboard()
    st.session_state.pop("ghost_auth", None)
    message = auth.message if auth else st.session_state.pop("auth_notice", "")
    with st.container(key="login"):
        brand()
        if message:
            st.info(message)
        if not configured():
            st.title("GHOST — Autonomous Digital Employee")
            st.subheader("From a high-level objective to verified work.")
            st.info(
                "In development. This preview shows the project scaffold only. "
                "Task execution, research and external integrations are unavailable."
            )
            st.caption("Check the Supabase URL and publishable key in local settings.")
            st.stop()
        with st.form("account", clear_on_submit=True):
            st.subheader("Access your workspace")
            st.text_input("Email", key="auth_email", max_chars=254)
            st.text_input("Password", type="password", key="auth_password", max_chars=1024)
            st.form_submit_button("Sign in", type="primary", width="stretch", on_click=_authenticate, args=(False,))
            if not hosted():
                st.form_submit_button("Create account", width="stretch", on_click=_authenticate, args=(True,))
        st.stop()
