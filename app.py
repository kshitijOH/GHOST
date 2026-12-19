"""Streamlit entry point for the GHOST development dashboard."""

import streamlit as st

from ghost.agents.employees import EMPLOYEES, research_prohibited, select_employee
from ghost.history_views import render_history
from ghost.google_views import render_gmail, render_google, render_sheets
from ghost.auth_views import logout, require_session
from ghost.dashboard import OBJECTIVE_LIMIT
from ghost.dashboard_views import (
    LivePlan, render_approval, render_downloads, render_execution, render_usage,
)

st.title("GHOST — Autonomous Digital Employee")
st.subheader("From a high-level objective to verified work.")

session = require_session()

# Publish the opaque request reference before enabling the submit callback.
if session.request_ref and st.query_params.get_all("request") != [session.request_ref]:
    st.query_params["request"] = session.request_ref

if not session.configured:
    st.info(
        "In development. This preview shows the project scaffold only. "
        "Task execution, research and external integrations are unavailable."
    )
    st.caption("Check the local Gemini key and model settings before running assignments.")
else:
    st.info(
        "The engine is connected. Run the built-in calculator example once "
        "in this session. The calculation uses no Gemini or Tavily requests."
    )
    st.button(
        "Run local engine check",
        on_click=session.run_local_check,
        disabled=session.started,
    )
    if session.result is not None:
        if session.result.status == "completed":
            st.success("Local engine check passed.")
        else:
            st.warning("Local engine check did not complete.")

        render_execution(session.result)

    def submit_assignment(request_id):
        live = LivePlan()
        try:
            session.submit(request_id, st.session_state.objective, st.session_state.employee,
                           on_plan=live.plan, on_event=live.event)
        finally:
            live.slot.empty()

    def clear_assignment(request_id):
        session.new_assignment(request_id)
        if not session.submitted:
            st.session_state.objective = ""

    st.subheader("New assignment")
    text = st.text_area(
        "Objective", key="objective", height=140, max_chars=OBJECTIVE_LIMIT,
        placeholder="Describe the work, constraints and deliverables you need.",
        disabled=session.submitted,
    )
    labels = {"auto": "Automatic", **{key: role.name for key, role in EMPLOYEES.items()}}
    selection = st.selectbox(
        "AI employee", list(labels), key="employee",
        format_func=lambda key: labels.get(key, "Invalid employee"),
        disabled=session.submitted,
    )
    try:
        profile = select_employee(text.strip(), selection)
    except ValueError:
        st.warning("Choose a listed employee.")
    else:
        st.markdown(f"**{profile.name}**")
        st.write(profile.instructions)
        tools = session.registry.catalogue(employee_id=profile.id)
        if research_prohibited(text):
            tools = [tool for tool in tools if tool.name != "web_research"]
        st.caption("Available capabilities")
        for tool in tools:
            st.write(f"• {tool.description}")
        if not tools:
            st.warning("No tools are configured for this employee.")

    history_notice = (
        "The server also attempts to save execution counts, verification references "
        "and verified file metadata. "
        if session.history_enabled else "Execution results stay in this session. "
    )
    st.caption(
        "Run assignment saves the assignment ID and selected employee to your "
        f"Supabase account. {history_notice}"
        "Running an assignment sends your objective to Gemini and may use Tavily "
        "for web research. Use non-sensitive information only."
    )
    st.button(
        "Run assignment", key="run_assignment", type="primary", disabled=session.submitted,
        on_click=submit_assignment, args=(session.submission_id,),
    )
    render_sheets(session)
    render_gmail(session)
    if session.issue:
        st.warning(session.issue)
    if session.review_notice:
        st.warning(session.review_notice)
    if session.assignment is not None:
        if session.assignment.status == "awaiting_approval":
            render_approval(session)
        elif session.assignment.state and session.assignment.state.approval_status == "denied" and not session.review_notice:
            st.warning("Action rejected. The proposed tool was not run.")
        elif session.assignment.status != "completed":
            st.warning("The assignment did not complete in full.")
        render_execution(session.assignment)
        render_downloads(session)
    render_usage(session)

render_history(session)
render_google(session.google)

st.button("Sign out", key="logout", on_click=logout)
if session.configured and session.can_reset:
    st.button("New assignment", on_click=clear_assignment, args=(session.submission_id,))
