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
from ghost.workspace_ui import configure_page, navigation

configure_page()
session = require_session()
navigation(session.configured, session.assignment is not None)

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
    heading, diagnostic = st.columns([3, 1], vertical_alignment="center")
    heading.title("What will you delegate today?", anchor="workspace")
    heading.caption("Brief your AI team, follow each task and review the evidence behind the results.")
    diagnostic.button(
        "Run local engine check", icon=":material/monitor_heart:",
        help="Run the calculator example once this session without Gemini or Tavily.",
        on_click=session.run_local_check,
        disabled=session.started,
    )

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

    work, team = st.columns([1.65, 1], gap="medium")
    composer = work.container(key="composer")
    with composer:
        st.subheader(":violet[:material/auto_awesome:] New assignment")
        text = st.text_area(
            "Objective", key="objective", height=192, label_visibility="collapsed", max_chars=OBJECTIVE_LIMIT,
            placeholder="Describe the outcome you want… Include any constraints, sources or file formats.",
            disabled=session.submitted,
        )
    with team.container(key="employee_card"):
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
            icon = {
                "research_analyst": "travel_explore",
                "data_analyst": "bar_chart",
                "document_specialist": "description",
                "executive_assistant": "work_outline",
            }[profile.id]
            st.markdown(f":violet[:material/{icon}:] **{profile.name}**")
            st.write(profile.instructions)
            tools = session.registry.catalogue(employee_id=profile.id)
            if research_prohibited(text):
                tools = [tool for tool in tools if tool.name != "web_research"]
            if tools:
                st.caption("Available capabilities")
                chips = [tool.name.replace("_", " ").title() for tool in tools]
                st.markdown(" ".join(f":violet-badge[{name}]" for name in chips))
                with st.expander("Capability details"):
                    for tool in tools:
                        st.write(f"• {tool.description}")
            else:
                st.warning("No tools are configured for this employee.")

    with composer:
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
            "Run assignment", key="run_assignment", type="primary", width="stretch",
            icon=":material/arrow_forward:", disabled=session.submitted,
            on_click=submit_assignment, args=(session.submission_id,),
        )
    if session.assignment is not None:
        st.subheader("Execution", anchor="execution")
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
    if session.result is not None:
        if session.result.status == "completed":
            st.success("Local engine check passed.")
        else:
            st.warning("Local engine check did not complete.")

        render_execution(session.result)

    render_sheets(session)
    render_gmail(session)
    with st.container(key="usage"):
        render_usage(session)

render_history(session)
render_google(session.google)

st.sidebar.button("Sign out", key="logout", on_click=logout)
if session.configured and session.can_reset:
    st.sidebar.button("New assignment", on_click=clear_assignment, args=(session.submission_id,))
