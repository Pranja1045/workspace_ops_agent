import os
import re
import json
import sqlite3
import imaplib
import smtplib
import email
from email.header import decode_header
from email.message import EmailMessage
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal, List

from pydantic import BaseModel, Field, field_validator
from langchain_core.tools import tool
from dotenv import load_dotenv

load_dotenv()
import os
import json
from pathlib import Path
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build

SCOPES = ["https://www.googleapis.com/auth/calendar.events"]


def _get_calendar_service():
    """Load Google Calendar credentials from Streamlit Secrets (Cloud) or local OAuth."""
    creds = None
    token_path = Path("./token.json")
    creds_path = Path("./credentials.json")

    # 1. Streamlit Cloud / environment secret check
    token_json_env = os.environ.get("GOOGLE_TOKEN_JSON")
    if not token_json_env:
        try:
            import streamlit as st
            if "GOOGLE_TOKEN_JSON" in st.secrets:
                token_json_env = st.secrets["GOOGLE_TOKEN_JSON"]
        except Exception:
            pass

    if token_json_env:
        info = json.loads(token_json_env) if isinstance(token_json_env, str) else dict(token_json_env)
        creds = Credentials.from_authorized_user_info(info, SCOPES)
    elif token_path.exists():
        creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)

    # 2. Refresh or run local browser OAuth flow
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
            if not token_json_env:
                token_path.write_text(creds.to_json(), encoding="utf-8")
        else:
            if not creds_path.exists():
                raise FileNotFoundError(
                    "No Google Calendar credentials found. Add GOOGLE_TOKEN_JSON to Streamlit Secrets "
                    "or place credentials.json in the project root."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(creds_path), SCOPES)
            creds = flow.run_local_server(port=0)
            token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("calendar", "v3", credentials=creds)
# ---------------------------------------------------------------------------
# Workspace Paths & Database Setup
# ---------------------------------------------------------------------------
NOTES_DIR = Path("./notes").resolve()
NOTES_DIR.mkdir(exist_ok=True)

DB_PATH = Path("./workspace.db")
AUDIT_LOG_PATH = Path("./audit.log")


def init_db() -> None:
    """Initialize SQLite database for the To-Do List and Calendar events."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS todos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task TEXT NOT NULL,
                priority TEXT NOT NULL,
                due_date TEXT,
                status TEXT DEFAULT 'pending',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                start_iso TEXT NOT NULL,
                end_iso TEXT NOT NULL,
                attendees TEXT,
                ics_path TEXT,
                created_at TEXT NOT NULL
            )
        """)
        conn.commit()


init_db()


def log_audit(tool_name: str, args: dict, decision: str, note: str = "") -> None:
    """Append an audit record (T5 mitigation)."""
    entry = {
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "tool": tool_name,
        "decision": decision,  # e.g., "PROPOSED", "APPROVED", "REJECTED", "EXECUTED_READ"
        "args": args,
        "note": note,
    }
    with open(AUDIT_LOG_PATH, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


# ---------------------------------------------------------------------------
# 1. SAFE TOOL (Read-Only) — Runs automatically without HITL pause
# ---------------------------------------------------------------------------
class ReadEmailsInput(BaseModel):
    limit: int = Field(default=3, ge=1, le=10, description="Max number of unread emails to fetch (1-10).")


@tool("read_emails", args_schema=ReadEmailsInput)
def read_emails(limit: int = 3) -> str:
    """Fetch recent unread emails from Gmail via IMAP. Output is wrapped in untrusted_data tags."""
    user = os.getenv("GMAIL_ADDRESS")
    password = os.getenv("GMAIL_APP_PASSWORD")

    if not user or not password:
        return "ERROR: GMAIL_ADDRESS or GMAIL_APP_PASSWORD missing in .env."

    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(user, password)
        mail.select("inbox")

        status, messages = mail.search(None, "UNSEEN")
        if status != "OK" or not messages[0]:
            mail.logout()
            return "No unread emails found."

        email_ids = messages[0].split()[-limit:]
        results: List[str] = []

        for eid in reversed(email_ids):
            _, msg_data = mail.fetch(eid, "(RFC822)")
            for part in msg_data:
                if isinstance(part, tuple):
                    msg = email.message_from_bytes(part[1])
                    raw_subj, enc = decode_header(msg["Subject"] or "")[0]
                    subject = raw_subj.decode(enc or "utf-8", errors="replace") if isinstance(raw_subj, bytes) else raw_subj
                    sender = msg.get("From", "Unknown")

                    body = ""
                    if msg.is_multipart():
                        for sub in msg.walk():
                            if sub.get_content_type() == "text/plain" and "attachment" not in str(sub.get("Content-Disposition")):
                                body = sub.get_payload(decode=True).decode("utf-8", errors="replace")
                                break
                    else:
                        body = msg.get_payload(decode=True).decode("utf-8", errors="replace")

                    # T1 Mitigation: Clearly delimit untrusted external text
                    results.append(
                        f"<untrusted_data source='email'>\n"
                        f"From: {sender}\n"
                        f"Subject: {subject}\n"
                        f"Body:\n{body[:1200]}\n"
                        f"</untrusted_data>"
                    )

        mail.logout()
        log_audit("read_emails", {"limit": limit}, "EXECUTED_READ", f"Fetched {len(results)} emails")
        return "\n\n".join(results)

    except Exception as e:
        return f"IMAP Error: {e}"

class ListCalendarEventsInput(BaseModel):
    max_results: int = Field(
        default=5,
        ge=1,
        le=20,
        description="Maximum number of upcoming calendar events to return (1-20).",
    )


@tool("list_calendar_events", args_schema=ListCalendarEventsInput)
def list_calendar_events(max_results: int = 5) -> str:
    """List upcoming events from the user's primary Google Calendar."""
    try:
        service = _get_calendar_service()
        now_iso = datetime.now(timezone.utc).isoformat()
        events_result = (
            service.events()
            .list(
                calendarId="primary",
                timeMin=now_iso,
                maxResults=max_results,
                singleEvents=True,
                orderBy="startTime",
            )
            .execute()
        )
        events = events_result.get("items", [])

        if not events:
            return "No upcoming events found on your Google Calendar."

        lines = []
        for idx, ev in enumerate(events, start=1):
            start = ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date", "Unknown")
            end = ev.get("end", {}).get("dateTime") or ev.get("end", {}).get("date", "Unknown")
            summary = ev.get("summary", "(No Title)")
            lines.append(f"{idx}. {summary} — {start} to {end}")

        log_audit("list_calendar_events", {"max_results": max_results}, "EXECUTED_READ", f"Fetched {len(events)} events")
        return "\n".join(lines)
    except Exception as e:
        return f"Google Calendar API Error: {e}"
# ---------------------------------------------------------------------------
# 2. SENSITIVE TOOLS (Write / External) — Protected by LangGraph HITL Gate
# ---------------------------------------------------------------------------
class SendEmailInput(BaseModel):
    to: str = Field(..., description="Recipient email address.")
    subject: str = Field(..., min_length=1, max_length=200, description="Email subject line.")
    body: str = Field(..., min_length=1, description="Plain text email body.")

    @field_validator("to")
    @classmethod
    def validate_email(cls, v: str) -> str:
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", v.strip()):
            raise ValueError("Invalid email address format.")
        return v.strip()


@tool("send_email", args_schema=SendEmailInput)
def send_email(to: str, subject: str, body: str) -> str:
    """Send an email via Gmail SMTP. MUST only be called after human approval."""
    user = os.getenv("GMAIL_ADDRESS")
    password = os.getenv("GMAIL_APP_PASSWORD")

    if not user or not password:
        return "ERROR: GMAIL_ADDRESS or GMAIL_APP_PASSWORD missing in .env."

    msg = EmailMessage()
    msg["From"] = user
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)

    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
            smtp.login(user, password)
            smtp.send_message(msg)
        return f"SUCCESS: Email sent to {to} with subject '{subject}'."
    except Exception as e:
        return f"SMTP Error: {e}"


class CreateCalendarEventInput(BaseModel):
    title: str = Field(..., min_length=1, max_length=150, description="Meeting or event title.")
    start_iso: str = Field(..., description="Start time in ISO format, e.g. 2026-12-22T15:00:00")
    end_iso: str = Field(..., description="End time in ISO format, e.g. 2026-12-22T15:30:00")
    attendees: str = Field(default="", description="Comma-separated attendee email addresses.")


@tool("create_calendar_event", args_schema=CreateCalendarEventInput)
def create_calendar_event(title: str, start_iso: str, end_iso: str, attendees: str = "") -> str:
    """Create a real event on the user's primary Google Calendar and log it in SQLite."""
    try:
        datetime.fromisoformat(start_iso)
        datetime.fromisoformat(end_iso)
    except ValueError:
        return "ERROR: start_iso and end_iso must be valid ISO-8601 strings (e.g. 2027-01-01T16:00:00)."

    event_body = {
        "summary": title,
        "start": {"dateTime": start_iso, "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": end_iso, "timeZone": "Asia/Kolkata"},
    }
    if attendees.strip():
        event_body["attendees"] = [
            {"email": addr.strip()} for addr in attendees.split(",") if addr.strip()
        ]

    try:
        service = _get_calendar_service()
        created = service.events().insert(calendarId="primary", body=event_body).execute()
        event_link = created.get("htmlLink", "")

        with sqlite3.connect(DB_PATH) as conn:
            conn.execute(
                "INSERT INTO calendar_events (title, start_iso, end_iso, attendees, ics_path, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (title, start_iso, end_iso, attendees, event_link, datetime.now(timezone.utc).isoformat()),
            )
            conn.commit()

        return f"SUCCESS: Created Google Calendar event '{title}'. Link: {event_link}"
    except Exception as e:
        return f"Google Calendar API Error: {e}"


class ManageTodoInput(BaseModel):
    task: str = Field(..., min_length=1, max_length=250, description="Actionable to-do item.")
    priority: Literal["low", "medium", "high"] = Field(default="medium", description="Task priority.")
    due_date: str = Field(default="", description="Optional due date (e.g. 2026-12-23).")


@tool("add_todo", args_schema=ManageTodoInput)
def add_todo(task: str, priority: str = "medium", due_date: str = "") -> str:
    """Add a curated task to the local SQLite to-do list."""
    with sqlite3.connect(DB_PATH) as conn:
        conn.execute(
            "INSERT INTO todos (task, priority, due_date, created_at) VALUES (?, ?, ?, ?)",
            (task, priority, due_date, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
    return f"SUCCESS: Added to-do '{task}' [priority={priority}, due={due_date or 'none'}]."


class SaveMeetingNoteInput(BaseModel):
    filename: str = Field(..., description="Short slug for the note, e.g. 'sprint_sync'. No slashes or extensions.")
    summary: str = Field(..., min_length=1, description="Concise summary of the meeting.")
    action_items: str = Field(..., min_length=1, description="Bulleted list of extracted action items.")


@tool("save_meeting_note", args_schema=SaveMeetingNoteInput)
def save_meeting_note(filename: str, summary: str, action_items: str) -> str:
    """Save structured meeting notes to a Markdown file strictly inside ./notes/ (path-traversal protected)."""
    # T3 Mitigation: Strip directory separators and dangerous characters
    clean_stem = re.sub(r"[^a-zA-Z0-9_-]", "_", os.path.basename(filename))[:50] or "meeting_note"
    target_path = (NOTES_DIR / f"{clean_stem}.md").resolve()

    if NOTES_DIR not in target_path.parents:
        return "ERROR: Invalid file path detected."

    md_content = (
        f"# Meeting Note: {clean_stem}\n\n"
        f"**Saved (UTC):** {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M')}\n\n"
        f"## Summary\n{summary}\n\n"
        f"## Action Items\n{action_items}\n"
    )
    target_path.write_text(md_content, encoding="utf-8")
    return f"SUCCESS: Saved meeting note to notes/{target_path.name}."


# Export tool groups cleanly for LangGraph
SAFE_TOOLS = [read_emails,list_calendar_events]
SENSITIVE_TOOLS = [send_email, create_calendar_event, add_todo, save_meeting_note]
ALL_TOOLS = SAFE_TOOLS + SENSITIVE_TOOLS