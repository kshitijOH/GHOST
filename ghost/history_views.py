"""Read-only dashboard history, separate from current work and approval controls."""

from base64 import b64encode

import streamlit as st

from ghost.agents.employees import EMPLOYEES
from ghost.dashboard import DashboardSession
from ghost.memory.recent import LIMIT
from ghost.memory.storage import MIME_TYPES, PRIVATE_MAX_BYTES

# Send verified bytes only over the authenticated Streamlit session. No reusable
# Streamlit media route or external script. Make the blob URL local and transient.
_private_file = st.components.v2.component("ghost_private_file", js="""
export default function({data, parentElement}) {
    const button = document.createElement("button");
    button.textContent = "Save verified " + data.filename;
    button.style.cssText = "font:inherit;color:white;background:#6347bd;border:1px solid #967df2;" +
        "border-radius:9px;padding:10px 16px;cursor:pointer;max-width:100%;overflow-wrap:anywhere";
    button.onclick = () => {
        const bytes = Uint8Array.from(atob(data.body), c => c.charCodeAt(0));
        const link = document.createElement("a");
        link.href = URL.createObjectURL(new Blob([bytes], {type: data.mime}));
        link.download = data.filename;
        link.click();
        setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };
    parentElement.replaceChildren(button);
}
""")


def private_download(filename: str, kind: str, content: bytes, key: str) -> None:
    _private_file(data={"filename": filename, "mime": MIME_TYPES[kind],
                        "body": b64encode(content).decode("ascii")}, key=key)


def render_history(session: DashboardSession) -> None:
    with st.container(key="history"):
        title, actions = st.columns([3, 1], vertical_alignment="center")
        title.subheader("Assignment history", anchor="history")
        st.caption(f"Latest {LIMIT} assignments, newest first. Times in UTC. Refresh for new results.")
        actions.button("Load history" if session.history is None else "Refresh history",
                  key="load_history", on_click=session.refresh_history)
        if session.history_error:
            st.warning("History unavailable. Check your connection and try loading again.")
            return
        if session.history is None:
            st.caption(":material/history: Load recent activity to review outcomes, checks and saved files.")
            return
        if not session.history:
            st.info("No assignments saved yet. Run an assignment above, then refresh history.")
            return

        items = {str(item.assignment.execution_id): item for item in session.history}

        def label(key):
            row = items[key]
            job = row.assignment
            status = row.outcome.status.title() if row.outcome else "No recorded outcome"
            return (f"{job.created_at:%Y-%m-%d %H:%M} · {EMPLOYEES[job.employee_id].name}"
                    f" · {status} · {key[:8]}")

        latest = session.history[0]
        recent = latest.outcome.status.title() if latest.outcome else "No recorded outcome"
        st.markdown(f"**Latest** · {EMPLOYEES[latest.assignment.employee_id].name} · "
                    f"{latest.assignment.created_at:%d %b, %H:%M} UTC · {recent}")
        selected = st.selectbox("Saved assignment", list(items), format_func=label)
        if selected not in items:
            return
        item = items[selected]
        st.caption(f"Execution ID {selected}")
        outcome = item.outcome
        if not outcome:
            st.info("No outcome recorded. Execution cannot be confirmed. "
                    "Work may still be running or may have stopped. Check affected work before "
                    "starting another assignment. History cannot resume work or restore approvals.")
            return
        st.write(f"**{outcome.status.title()}** · {outcome.completed_count}/{outcome.task_count} "
                 f"tasks completed · {outcome.duration_ms:,} ms")
        st.caption(f"Outcome recorded {outcome.recorded_at:%Y-%m-%d %H:%M:%S} UTC")
        if item.checks:
            st.markdown("**Recorded verification results**")
            st.table([{"Task ID": str(p.task_id), "Verification": p.status.value.replace("_", " ").title(),
                       "Recorded (UTC)": p.recorded_at.strftime("%Y-%m-%d %H:%M:%S")}
                      for p in item.checks])
        else:
            st.caption("No task verification records.")
        if item.files:
            st.markdown("**Recorded file metadata**")
            st.table([{"Task ID": str(a.task_id), "Format": a.file_type.upper(),
                       "Bytes": a.size_bytes, "Recorded verification": a.verification.title()}
                      for a in item.files])

            if session.storage_enabled:
                st.caption("Metadata alone cannot confirm a private copy. Retrieve to verify it.")
                for row in item.files:
                    if row.size_bytes > PRIVATE_MAX_BYTES:
                        st.caption(f"{row.file_type.upper()} · Above the 4 MiB private storage limit.")
                        continue
                    if st.button(f"Check & retrieve {row.file_type.upper()} · {str(row.task_id)[:8]}",
                                 key=f"retrieve_{row.artifact_id}"):
                        content = session.retrieve(row)
                        if content is None:
                            st.warning("Private copy unavailable, unverified or transfer limit reached.")
                        else:
                            private_download(f"{row.artifact_id}.{row.file_type}", row.file_type,
                                             content, f"file_{row.artifact_id}")
