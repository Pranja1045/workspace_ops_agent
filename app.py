import re
import uuid
import sqlite3
from pathlib import Path

import streamlit as st
from langchain_core.messages import HumanMessage, AIMessage, ToolMessage

from agent import workspace_agent, SENSITIVE_TOOL_NAMES
from tools import DB_PATH, NOTES_DIR, AUDIT_LOG_PATH, log_audit

st.set_page_config(page_title="Workspace Ops Agent", layout="wide")

# ---------------------------------------------------------------------------
# WhatsApp-Inspired Card & Chat Styling + Dynamic Scrollable Chat Height
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
    /* Dynamic height for the main scrollable chat container */
    div[data-testid="stVerticalBlockBorderWrapper"] > div[style*="height"] {
        height: calc(100vh - 230px) !important;
        max-height: calc(100vh - 230px) !important;
        min-height: 260px !important;
        overflow-y: auto !important;
        background-color: #0b141a;
        border-radius: 12px;
        padding: 10px;
    }
    /* WhatsApp-style bubble cards for To-Do, Calendar, and Notes */
    .wa-card {
        background-color: #202c33;
        border-left: 4px solid #00a884;
        border-radius: 10px;
        padding: 10px 14px;
        margin-bottom: 8px;
        color: #e9edef;
        font-size: 0.92rem;
        line-height: 1.45;
    }
    .wa-card-high {
        border-left-color: #f15c6d;
    }
    .wa-card-meta {
        color: #8696a0;
        font-size: 0.78rem;
        margin-top: 4px;
    }
    /* WhatsApp-style chat bubbles */
    .wa-bubble-user {
        background-color: #005c4b;
        color: #e9edef;
        padding: 9px 13px;
        border-radius: 12px 12px 2px 12px;
        margin: 6px 0 6px auto;
        max-width: 82%;
        width: fit-content;
        font-size: 0.93rem;
        line-height: 1.45;
    }
    .wa-bubble-agent {
        background-color: #202c33;
        color: #e9edef;
        padding: 9px 13px;
        border-radius: 12px 12px 12px 2px;
        margin: 6px auto 6px 0;
        max-width: 85%;
        width: fit-content;
        font-size: 0.93rem;
        line-height: 1.45;
    }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("Workspace Ops Agent")

# ---------------------------------------------------------------------------
# Session State & Helpers
# ---------------------------------------------------------------------------
# Persist the active thread_id in the URL (?thread=...) so F5 reloads it
if "thread_id" not in st.session_state:
    if "thread" in st.query_params:
        st.session_state.thread_id = st.query_params["thread"]
    else:
        new_id = str(uuid.uuid4())
        st.session_state.thread_id = new_id
        st.query_params["thread"] = new_id

config = {"configurable": {"thread_id": st.session_state.thread_id}}

if "messages" not in st.session_state:
    st.session_state.messages = []

config = {"configurable": {"thread_id": st.session_state.thread_id}}


def extract_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [
            b.get("text", "") if isinstance(b, dict) and b.get("type") == "text" else (b if isinstance(b, str) else "")
            for b in content
        ]
        return "\n".join(p for p in parts if p).strip()
    return str(content)


def get_pending_tool_calls():
    snapshot = workspace_agent.get_state(config)
    if snapshot.next and "sensitive_tools_node" in snapshot.next:
        last_msg = snapshot.values["messages"][-1]
        return getattr(last_msg, "tool_calls", [])
    return []


def sync_chat_display():
    snapshot = workspace_agent.get_state(config)
    if not snapshot.values or "messages" not in snapshot.values:
        return
    display = []
    for m in snapshot.values["messages"]:
        if isinstance(m, HumanMessage):
            display.append(("user", extract_text(m.content)))
        elif isinstance(m, AIMessage) and m.content:
            text = extract_text(m.content)
            if text:
                display.append(("assistant", text))
    st.session_state.messages = display
if "messages" not in st.session_state:
    st.session_state.messages = []
    sync_chat_display()

# ---------------------------------------------------------------------------
# Sidebar
# ---------------------------------------------------------------------------
with st.sidebar:
    st.header("Session")
    if st.button("New Conversation", use_container_width=True):
        new_id = str(uuid.uuid4())
        st.session_state.thread_id = new_id
        st.query_params["thread"] = new_id
        st.session_state.messages = []
        st.rerun()

    st.markdown("---")
    st.caption("**Security Status**")
    st.success("HITL Gate: `ACTIVE`")
    st.info(f"Protected: {', '.join(sorted(SENSITIVE_TOOL_NAMES))}")


# ---------------------------------------------------------------------------
# Main 2-Column Layout
# ---------------------------------------------------------------------------
left_col, right_col = st.columns([1.2, 1])

with left_col:
    st.subheader("Command Center")

    chat_container = st.container(height=500, border=True)
    with chat_container:
        if not st.session_state.messages:
            st.caption("Ask to check emails, take meeting notes, schedule events, or add to-dos.")
        for role, content in st.session_state.messages:
            # Remove any stray Markdown marks (** or `)
            cleaned = content.replace("**", "").replace("`", "")

            if role == "user":
                safe_html = cleaned.replace("\n", "<br>")
                st.markdown(f'<div class="wa-bubble-user">{safe_html}</div>', unsafe_allow_html=True)
            else:
                # Split numbered items (e.g. "1. ", "2. ") into separate WhatsApp bubbles
                parts = re.split(r"\n(?=\d+\.\s)", cleaned.strip())
                for part in parts:
                    part = part.strip()
                    if not part:
                        continue
                    safe_html = part.replace("\n", "<br>")
                    st.markdown(f'<div class="wa-bubble-agent">{safe_html}</div>', unsafe_allow_html=True)

    pending_calls = get_pending_tool_calls()
    user_input = st.chat_input(
        "Type a message...",
        disabled=bool(pending_calls),
    )

    if user_input:
        with st.spinner("Thinking..."):
            workspace_agent.invoke({"messages": [HumanMessage(content=user_input)]}, config)
        sync_chat_display()
        st.rerun()


with right_col:
    st.subheader("Approval Queue")
    pending_calls = get_pending_tool_calls()

    if pending_calls:
        st.warning("Execution **PAUSED** — Review or edit proposed action(s):")
        edited_calls = []

        for idx, tc in enumerate(pending_calls):
            risk = "HIGH RISK (External)" if tc["name"] == "send_email" else "MEDIUM RISK (Local)"
            badge_color = "red" if tc["name"] == "send_email" else "orange"
            new_args = {}

            with st.container(border=True):
                st.markdown(f"**Tool:** `{tc['name']}` &nbsp; | &nbsp; :{badge_color}[{risk}]")
                for k, v in tc["args"].items():
                    widget_key = f"edit_{tc['id']}_{k}_{idx}"
                    val_str = "" if v is None else str(v)
                    if k in ("body", "summary", "action_items") or len(val_str) > 80:
                        new_args[k] = st.text_area(k, value=val_str, key=widget_key, height=110)
                    else:
                        new_args[k] = st.text_input(k, value=val_str, key=widget_key)

            edited_calls.append({
                "name": tc["name"],
                "args": new_args,
                "id": tc["id"],
                "type": "tool_call",
            })

        btn_approve, btn_reject = st.columns(2)
        with btn_approve:
            if st.button("Approve & Execute", type="primary", use_container_width=True):
                snapshot = workspace_agent.get_state(config)
                last_ai_msg = snapshot.values["messages"][-1]

                # Apply edited tool call args back into LangGraph state before resuming
                updated_msg = AIMessage(
                    content=last_ai_msg.content,
                    tool_calls=edited_calls,
                    id=last_ai_msg.id,
                )
                workspace_agent.update_state(config, {"messages": [updated_msg]})

                for tc in edited_calls:
                    log_audit(tc["name"], tc["args"], "APPROVED_EDITED", "Human reviewed/edited and approved in UI")

                with st.spinner("Executing..."):
                    workspace_agent.invoke(None, config)
                sync_chat_display()
                st.rerun()

        with btn_reject:
            if st.button("Reject Action", type="secondary", use_container_width=True):
                rejection_messages = []
                for tc in pending_calls:
                    log_audit(tc["name"], tc["args"], "REJECTED", "Human rejected in UI")
                    rejection_messages.append(
                        ToolMessage(
                            tool_call_id=tc["id"],
                            content=f"Action '{tc['name']}' was REJECTED by the human reviewer. Do not retry it.",
                        )
                    )
                workspace_agent.update_state(
                    config,
                    {"messages": rejection_messages},
                    as_node="sensitive_tools_node",
                )
                with st.spinner("Resuming..."):
                    workspace_agent.invoke(None, config)
                sync_chat_display()
                st.rerun()
    else:
        st.caption("No pending sensitive actions.")

    st.markdown("---")

    tab_todo, tab_cal, tab_notes, tab_audit = st.tabs(
        ["To-Do List", "Calendar", "Meeting Notes", "Audit Log"]
    )

    with tab_todo:
        with sqlite3.connect(DB_PATH) as conn:
            rows = conn.execute(
                "SELECT id, task, priority, due_date, status FROM todos ORDER BY id DESC"
            ).fetchall()
        if rows:
            for row_id, task, prio, due, status in rows:
                extra = "wa-card-high" if prio == "high" else ""
                is_done = status.lower() == "done"
                title_html = f"<del>{task}</del>" if is_done else f"<strong>{task}</strong>"

                c_card, c_done, c_del = st.columns([4.2, 0.9, 0.9])
                with c_card:
                    st.markdown(
                        f'<div class="wa-card {extra}">'
                        f'{title_html}'
                        f'<div class="wa-card-meta">Priority: {prio.upper()} &nbsp;•&nbsp; Due: {due or "none"} &nbsp;•&nbsp; {status}</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with c_done:
                    btn_label = "↩" if is_done else "✓"
                    if st.button(btn_label, key=f"todo_toggle_{row_id}", help="Toggle done/pending"):
                        new_status = "pending" if is_done else "done"
                        with sqlite3.connect(DB_PATH) as conn:
                            conn.execute("UPDATE todos SET status = ? WHERE id = ?", (new_status, row_id))
                            conn.commit()
                        st.rerun()
                with c_del:
                    if st.button("🗑", key=f"todo_del_{row_id}", help="Delete task"):
                        with sqlite3.connect(DB_PATH) as conn:
                            conn.execute("DELETE FROM todos WHERE id = ?", (row_id,))
                            conn.commit()
                        st.rerun()
        else:
            st.caption("No to-do items yet.")

    with tab_cal:
        with sqlite3.connect(DB_PATH) as conn:
            events = conn.execute(
                "SELECT id, title, start_iso, end_iso, attendees, ics_path FROM calendar_events ORDER BY id DESC"
            ).fetchall()
        if events:
            for ev_id, title, start_iso, end_iso, attendees, link_or_path in events:
                c_card, c_del = st.columns([5, 1])
                with c_card:
                    link_html = (
                        f'<br><a href="{link_or_path}" target="_blank" style="color:#00a884;">Open in Google Calendar</a>'
                        if link_or_path and str(link_or_path).startswith("http")
                        else ""
                    )
                    st.markdown(
                        f'<div class="wa-card">'
                        f'<strong>{title}</strong>'
                        f'<div class="wa-card-meta">{start_iso} → {end_iso}<br>Attendees: {attendees or "none"}{link_html}</div>'
                        f'</div>',
                        unsafe_allow_html=True,
                    )
                with c_del:
                    if st.button("🗑", key=f"cal_del_{ev_id}", help="Remove from local calendar list"):
                        with sqlite3.connect(DB_PATH) as conn:
                            conn.execute("DELETE FROM calendar_events WHERE id = ?", (ev_id,))
                            conn.commit()
                        st.rerun()
        else:
            st.caption("No calendar events yet.")

    with tab_notes:
        note_files = sorted(NOTES_DIR.glob("*.md"), reverse=True)
        if note_files:
            selected = st.selectbox("Select note", note_files, format_func=lambda p: p.name)
            st.markdown(
                f'<div class="wa-card">{selected.read_text(encoding="utf-8").replace(chr(10), "<br>")}</div>',
                unsafe_allow_html=True,
            )
        else:
            st.caption("No meeting notes saved yet.")

    with tab_audit:
        if AUDIT_LOG_PATH.exists():
            lines = AUDIT_LOG_PATH.read_text(encoding="utf-8").strip().splitlines()
            st.code("\n".join(lines[-20:]), language="json")
        else:
            st.caption("No audit events logged yet.")