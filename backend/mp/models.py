from datetime import datetime
from typing import Annotated
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, field_validator

PositiveID = Annotated[int, Field(gt=0)]
class Model(BaseModel):
    model_config = ConfigDict(extra='forbid')

class TaskCreate(Model):
    title: str = Field(min_length=1, max_length=500)
    project: PositiveID | None = None
    due_date: AwareDatetime | None = None
    description: str = Field(default='', max_length=20000)
    @field_validator('title')
    @classmethod
    def title_not_blank(cls, v):
        if not v.strip(): raise ValueError('Title cannot be blank')
        return v.strip()

class TaskUpdate(Model):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=20000)
    due_date: AwareDatetime | None = None
    done: bool | None = None
    @field_validator('title')
    @classmethod
    def title_valid(cls, v):
        if v is not None and not v.strip(): raise ValueError('Title cannot be blank')
        return v.strip() if v else v

class SessionCreate(Model):
    task_id: PositiveID
    start: AwareDatetime
    duration_minutes: int = Field(ge=5, le=480)
    operation_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,100}$')

class SessionMove(Model):
    start: AwareDatetime
    duration_minutes: int = Field(ge=5, le=480)
    etag: str = Field(min_length=1, max_length=200)

class LocalTask(Model):
    focus: bool | None = None
    estimate_minutes: int | None = Field(default=None, ge=5, le=480)

class Note(Model):
    text: str = Field(max_length=10000)

class AgendaEvent(BaseModel):
    uid: str
    instance_id: str
    title: str
    start: AwareDatetime
    end: AwareDatetime
    all_day: bool
    busy: bool
    source: str
    etag: str
    recurring: bool
    session_id: str | None
    task_id: int | None

class CalendarIssue(BaseModel):
    calendar: str
    error: str

class AgendaResponse(BaseModel):
    events: list[AgendaEvent]
    errors: list[CalendarIssue]
    complete: bool
    refreshed_at: AwareDatetime

class TaskResponse(BaseModel):
    model_config = ConfigDict(extra='allow')
    id: int
    title: str
    project_id: int
    done: bool
    due_date: AwareDatetime | None = None
    url: str
    updated: AwareDatetime

class TaskPage(BaseModel):
    items: list[TaskResponse]
    next_cursor: int | None

class Window(BaseModel):
    start: AwareDatetime
    end: AwareDatetime

class FreeTimeResponse(BaseModel):
    windows: list[Window]
    timezone: str
    buffer_minutes: int
    refreshed_at: AwareDatetime

class PreviewResponse(Window):
    conflicts: list[AgendaEvent]
    checked_at: AwareDatetime

class SessionResponse(Window):
    session_id: str
    etag: str
    task_id: int
    source: str
