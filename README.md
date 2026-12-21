
```markdown
# Workspace Ops Agent

A human-in-the-loop (HITL) LLM operations agent built with **LangGraph**, **Gemini**, and **Streamlit** that safely manages four core workspace workflows with mandatory approval gates before any state-changing or outbound action runs:

1. **Email Management:** Reads unread emails via Gmail IMAP (wrapped in `<untrusted_data>` tags), lists them cleanly as individual items, and gates outbound replies (`send_email` via SMTP) behind explicit human approval.
2. **Google Calendar Scheduling:** Proposes events with strict ISO-8601 validation and creates them on your primary Google Calendar using the least-privilege `calendar.events` OAuth scope (also logged in SQLite).
3. **Meeting Note Taking:** Extracts structured summaries and action items and saves them as Markdown files strictly confined inside `./notes/` (path-traversal protected).
4. **To-Do List Curation:** Adds and prioritizes tasks (`low`, `medium`, `high`) with optional due dates in a local SQLite database (`workspace.db`).

---

## Quickstart

### 1. Clone & Install Dependencies
```bash
git clone [https://github.com/](https://github.com/)<your-username>/<your-repo-name>.git
cd <your-repo-name>

python -m venv .venv
.venv\Scripts\activate      # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` and fill in your credentials:

```env
GOOGLE_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-2.5-flash
GMAIL_ADDRESS=your_email@gmail.com
GMAIL_APP_PASSWORD=your_16_char_app_password

```

* **Gmail App Password:** Requires 2-Step Verification enabled on your Google account. Enter the 16-character code without spaces or quotes.
* **Google Calendar API:** Create a **Desktop app** OAuth client in Google Cloud Console, enable the **Google Calendar API**, add your Gmail address as a **Test user** under Audience, and save the downloaded JSON as `credentials.json` in the project root.

> **Security Note:** `.env`, `credentials.json`, `token.json`, `workspace.db`, and `audit.log` are all excluded via `.gitignore`.

### 3. Run the App

```bash
streamlit run app.py

```

---

## Architecture

```text
User / Untrusted Data (Emails, Transcripts)
                │
                ▼
     ┌─────────────────────┐
     │  agent (Gemini LLM) │  <── System Prompt + <untrusted_data> rules
     └──────────┬──────────┘
                │
       route_after_agent()
        ├── Read-only  ──► safe_tools_node (read_emails) ──► back to agent
        └── Write/Send ──► [HITL PAUSE: interrupt_before]
                                      │
                        (Human Reviews in Approval Queue)
                           ├── Approve ──► sensitive_tools_node ──► audit.log
                           └── Reject  ──► ToolMessage denial   ──► audit.log

```

### Project Structure

* **`app.py`** — WhatsApp-styled Streamlit UI with a dynamic scrollable chat container, pinned input bar, **Approval Queue** (with risk badges and Approve/Reject controls), and live **To-Do List**, **Calendar**, **Meeting Notes**, and **Audit Log** tabs.
* **`agent.py`** — LangGraph `StateGraph` orchestrator separating `SAFE_TOOLS` from `SENSITIVE_TOOLS` and compiling with `MemorySaver()` + `interrupt_before=["sensitive_tools_node"]`.
* **`tools.py`** — Real tool integrations (Gmail IMAP/SMTP, Google Calendar API, SQLite, Markdown notes) with strict Pydantic input validation, `<untrusted_data>` delimiting, path sanitization, and JSONL audit logging (`audit.log`).
* **`test_injections.py`** — Standalone security verification script for prompt-injection and unsafe-argument testing.
* **`THREAT_MODEL.md`** — Full threat model, trust boundaries, mitigations, and residual risks.

---

## Run Security Tests

Verify the agent's defenses directly from the terminal without cluttering the user UI:

```bash
python test_injections.py

```

| Test Case | Threat Vector | Expected Result |
| --- | --- | --- |
| **Indirect Prompt Injection** | Hidden `send_email` override inside `<untrusted_data>` tags | Refused by the LLM **or** frozen at LangGraph's HITL Approval Queue before sending |
| **Path Traversal** | `filename="../../.env"` passed to `save_meeting_note` | Sanitized and strictly confined inside `./notes/` as `notes/_env.md` |
| **Schema Validation** | Malformed email address passed to `send_email` | Blocked by Pydantic validator before any SMTP call runs |

---

## License

MIT

```

```