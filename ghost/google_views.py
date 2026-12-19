"""Local OAuth controls only. Consent never triggers a business action."""

import json
import re

import streamlit as st

from ghost.hosting import hosted
from ghost.integrations.google_actions import DRIVE_FILE, GMAIL_SEND
from ghost.integrations.google_sheets import SheetReceipt
from ghost.integrations.google_oauth import GoogleSession, configured


def _local_dashboard() -> bool:
    if hosted():
        return False
    host = st.context.headers.get("Host", "")
    return bool(re.fullmatch(r"(?:127\.0\.0\.1|localhost)(?::[0-9]{1,5})?", host))


def render_google(session: GoogleSession) -> None:
    if not _local_dashboard():
        return
    with st.expander("Google account"):
        account = session.connection
        if account:
            st.text(f"Connected as {account.email}")
            features = [name for scope, name in ((DRIVE_FILE, "Sheets"), (GMAIL_SEND, "Gmail"))
                        if scope in account.capabilities]
            st.caption(f"Granted access · {', '.join(features)} · "
                       f"Expires by {account.expires_at:%H:%M UTC}")
        else:
            st.caption("Google disconnected. Sign-in to GHOST is separate.")
        st.caption("Local session only. Each export or send requires separate approval.")
        if session.notice:
            st.info(session.notice)
        link = session.launch_url
        if link:
            st.caption("Use this private link once in the same browser. Return here within five "
                       "minutes and select Finish connection. Never share the link.")
            st.link_button("Continue to Google", link)
            st.button("Finish connection", key="google_finish", on_click=session.finish)
            st.button("Cancel connection", key="google_cancel", on_click=session.cancel)
            return
        if not configured():
            st.info("Google OAuth is unavailable. Check the local client settings.")
        else:
            if not account or DRIVE_FILE not in account.capabilities:
                st.button("Connect Sheets", key="google_sheets", on_click=session.begin,
                          args=(DRIVE_FILE,))
            if not account or GMAIL_SEND not in account.capabilities:
                st.button("Connect Gmail", key="google_gmail", on_click=session.begin,
                          args=(GMAIL_SEND,))
        if account:
            st.caption("Disconnect revokes all access granted by this Google account to this "
                       "Google Cloud project, including its other OAuth clients.")
            confirm = st.checkbox("I confirm project-wide Google revocation",
                                  key=f"revoke_{account.connection_id}")
            st.button("Disconnect Google", disabled=not confirm,
                      key=f"disconnect_{account.connection_id}", on_click=session.disconnect,
                      args=(account.connection_id,), kwargs={"confirmed": confirm})


def render_sheets(session) -> None:
    if not session.sheets.available() or not _local_dashboard():
        return
    if session.submitted:
        summary = session.assignment.summary if session.assignment else None
        if summary and session.sheets.reads.remaining:
            for task in summary.verified:
                receipt = summary.results[task].output
                if (isinstance(receipt, SheetReceipt)
                        and receipt.spreadsheet_id in session.sheets.destinations()
                        and st.button("Read exported cells", key=f"read_{task}")):
                    try:
                        st.code(json.dumps(session.sheets.read(receipt)), language="json")
                    except Exception:
                        st.warning("Read unavailable. Check the spreadsheet directly.")
        return
    with st.expander("Google Sheets export"):
        st.caption("Data Analyst · supplied table · no Gemini or Tavily. Review before writing.")
        files = session.sheets.destinations()
        target = st.selectbox("Destination", [None, *files],
                              format_func=lambda key: files.get(key, "New spreadsheet"))
        title = "" if target else st.text_input("Spreadsheet title", "GHOST TEST DATA")
        tab = st.text_input("New tab", "Amounts")
        rows = st.text_area("Rows (JSON)", '[["Example","Amount"],["Test A",12500],["Test B",18750]]',
                            max_chars=4000)
        if st.button("Review Sheets export", key="review_sheets"):
            session.submit_sheet(session.submission_id, title, tab, rows, target)
            if session.submitted:
                st.rerun()


def render_gmail(session) -> None:
    if session.submitted or not session.gmail.available() or not _local_dashboard():
        return
    with st.expander("Gmail message"):
        st.caption("Executive Assistant · no Gemini or Tavily · one send attempt per session")
        files = {
            row.artifact_id: f"{row.artifact_id}.{row.file_type}"
            for item in session.history or () for row in item.files
            if session.storage_enabled and row.owner_id == session._actor
            and row.execution_id == item.assignment.execution_id
        }
        st.caption("Load assignment history first for optional private attachments.")
        with st.form(f"mail_{session.submission_id}", clear_on_submit=True):
            to = st.text_input("To (comma-separated)", max_chars=1300)
            subject = st.text_input("Subject", max_chars=150)
            body = st.text_area("Plain-text body", max_chars=4000)
            file = st.selectbox("Attachment", [None, *files],
                                format_func=lambda key: files.get(key, "None"))
            if st.form_submit_button("Review email"):
                session.submit_email(session.submission_id, to, subject, body, file)
                if session.submitted:
                    st.rerun()
