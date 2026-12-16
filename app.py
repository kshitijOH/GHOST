"""Streamlit entry point for the GHOST development dashboard."""

import streamlit as st

from ghost.agents.employees import EMPLOYEES, select_employee
from ghost.dashboard import OBJECTIVE_LIMIT, DashboardSession
from ghost.dashboard_views import (
    LivePlan, render_approval, render_downloads, render_execution, render_usage,
)

st.title("GHOST — Autonomous Digital Employee")
st.subheader("From a high-level objective to verified work.")

if "ghost_session" not in st.session_state:
    st.session_state.ghost_session = DashboardSession()
session = st.session_state.ghost_session

if not session.configured:
    st.info(
        "In development. This preview shows the project scaffold only. "
        "Task execution, research and external integrations are unavailable."
    )
    st.caption("Check the local Gemini key and model settings before running assignments.")
else:
    st.info(
        "The engine is connected. Run the built-in calculator example once "
        "in this session. This check makes no external requests."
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
        st.caption("Available capabilities")
        for tool in tools:
            st.write(f"• {tool.description}")
        if not tools:
            st.warning("No tools are configured for this employee.")

    st.caption(
        "Running an assignment sends your objective to Gemini and may use Tavily "
        "for web research. Use non-sensitive information only."
    )
    st.button(
        "Run assignment", key="run_assignment", type="primary", disabled=session.submitted,
        on_click=submit_assignment, args=(session.submission_id,),
    )
    if session.issue:
        st.warning(session.issue)
    if session.assignment is not None:
        if session.assignment.status == "awaiting_approval":
            render_approval(session)
        elif session.assignment.state and session.assignment.state.approval_status == "denied":
            st.warning("Action rejected. The proposed tool was not run.")
        elif session.assignment.status != "completed":
            st.warning("The assignment did not complete in full.")
        render_execution(session.assignment)
        render_downloads(session)
    if session.can_reset:
        st.button("New assignment", on_click=clear_assignment, args=(session.submission_id,))
    render_usage(session)
