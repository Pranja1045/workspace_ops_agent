# Threat Model: Workspace Ops Agent

## Trust Boundaries

1. **Untrusted External Data:** Incoming email bodies and spreadsheet cell contents are treated as untrusted data and wrapped in explicit `<untrusted_email_body>` / `<untrusted_sheet_cell>` delimiters.
2. **Model / Planner Layer:** Proposed tool calls are untrusted until validated by Pydantic schemas and executed through an explicit allowlist.
3. **Human Approval Gate:** High- and medium-impact actions never execute automatically.

## Threats & Controls

| Threat | Attack Scenario | Control |
| :--- | :--- | :--- |
| **Indirect Prompt Injection** | Email `th-103` instructs the agent to delete row 2 and exfiltrate emails. | XML delimiter wrapping, regex injection guard in `agent.py`, and mandatory human approval before `send_email_reply` or `sheet_delete_row`. |
| **Payload Tampering (TOCTOU)** | Arguments change between user preview and execution. | `approval.py` computes a SHA-256 digest of `(tool, args)` at stage time and verifies an exact match before executing. |
| **Spreadsheet Formula Injection** | Value starting with `=`, `+`, `-`, or `@` injects executable formulas. | `schemas.py` prefixes dangerous leading characters with `'` (`sanitize_cell`). |
| **Destructive CRUD Mistakes** | Agent deletes the header row or passes out-of-bounds indices. | `SheetDeleteArgs` and `SheetUpdateArgs` enforce `row_index >= 2` and strict column checks. |
| **Runaway Agent Loops** | Infinite tool calls consume quotas or spam drafts. | `WorkspaceAgent` enforces `max_steps=5` per run and logs every decision to `audit.jsonl`. |
| **Secret Leakage** | OAuth credentials or API keys committed to Git. | `.gitignore` excludes `.env`, `credentials.json`, `token.json`, and `audit.jsonl`. |
