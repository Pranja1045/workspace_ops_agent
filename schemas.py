from typing import Any, List, Literal
from pydantic import BaseModel, Field, field_validator

DANGEROUS_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_cell(val: Any) -> Any:
    if isinstance(val, str) and val.startswith(DANGEROUS_PREFIXES):
        return "'" + val
    return val


class ReplyDraftArgs(BaseModel):
    thread_id: str = Field(..., min_length=1, max_length=64)
    to: str = Field(..., min_length=3, max_length=254)
    subject: str = Field(..., min_length=1, max_length=200)
    body: str = Field(..., min_length=1, max_length=5000)


class SendDraftArgs(BaseModel):
    draft_id: str = Field(..., min_length=1, max_length=64)


class TaskItem(BaseModel):
    title: str = Field(..., min_length=1, max_length=160)
    priority: Literal["High", "Medium", "Low"] = "Medium"
    source: str = Field(default="user", max_length=80)
    done: bool = False


class CurateTasksArgs(BaseModel):
    items: List[TaskItem] = Field(..., min_length=1, max_length=25)


class SheetCreateArgs(BaseModel):
    values: List[str] = Field(..., min_length=1, max_length=10)

    @field_validator("values")
    @classmethod
    def clean_values(cls, vals: List[str]) -> List[str]:
        return [str(sanitize_cell(v)) for v in vals]


class SheetUpdateArgs(BaseModel):
    row_index: int = Field(..., ge=2, le=500)
    col_name: str = Field(..., min_length=1, max_length=64)
    value: str = Field(..., max_length=500)

    @field_validator("value")
    @classmethod
    def clean_value(cls, val: str) -> str:
        return str(sanitize_cell(val))


class SheetDeleteArgs(BaseModel):
    row_index: int = Field(..., ge=2, le=500)
