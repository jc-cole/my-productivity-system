from datetime import date, datetime
from typing import Annotated, Literal
from pydantic import BaseModel, ConfigDict, Field, AwareDatetime, field_validator

PositiveID = Annotated[int, Field(gt=0)]
class Model(BaseModel):
    model_config = ConfigDict(extra='forbid')

class TaskCreate(Model):
    title: str = Field(min_length=1, max_length=500)
    project: PositiveID | None = None
    due_date: AwareDatetime | None = None
    description: str = Field(default='', max_length=20000)
    priority: int | None = Field(default=None, ge=0, le=5)
    @field_validator('title')
    @classmethod
    def title_not_blank(cls, v):
        if not v.strip(): raise ValueError('Title cannot be blank')
        return v.strip()

class AssistantTaskCreate(TaskCreate):
    operation_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,100}$')
    estimate_minutes: int | None = Field(default=None, ge=5, le=480)

class AssistantProjectCreate(Model):
    title: str = Field(min_length=1, max_length=250)
    description: str = Field(default='', max_length=20000)
    parent_project_id: PositiveID | None = None
    operation_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,100}$')

    @field_validator('title')
    @classmethod
    def nonblank_title(cls, value):
        if not value.strip(): raise ValueError('Title cannot be blank')
        return value.strip()

class TaskUpdate(Model):
    title: str | None = Field(default=None, min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=20000)
    due_date: AwareDatetime | None = None
    done: bool | None = None
    priority: int | None = Field(default=None, ge=0, le=5)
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

class AssistantSessionCreate(SessionCreate):
    allow_outside_working_hours: bool = False

class AssistantSessionMove(SessionMove):
    allow_outside_working_hours: bool = False

class LocalTask(Model):
    focus: bool | None = None
    estimate_minutes: int | None = Field(default=None, ge=5, le=480)

class Note(Model):
    text: str = Field(max_length=10000)

class AssistantNote(Model):
    text: str = Field(max_length=10000)
    mode: Literal['append','replace'] = 'append'

class PersonalEventCreate(Model):
    operation_id: str = Field(pattern=r'^[a-zA-Z0-9_-]{8,100}$')
    title: str = Field(min_length=1,max_length=500)
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    description: str = Field(default='',max_length=20000)
    location: str = Field(default='',max_length=2000)
    calendar_path: str | None = Field(default=None,max_length=500)
    @field_validator('title')
    @classmethod
    def nonblank_title(cls, value):
        if not value.strip(): raise ValueError('Title cannot be blank')
        return value.strip()

class PersonalEventUpdate(Model):
    etag: str = Field(min_length=1,max_length=200)
    title: str | None = Field(default=None,min_length=1,max_length=500)
    description: str | None = Field(default=None,max_length=20000)
    location: str | None = Field(default=None,max_length=2000)
    start: AwareDatetime | None = None
    end: AwareDatetime | None = None
    start_date: date | None = None
    end_date: date | None = None
    @field_validator('title')
    @classmethod
    def nonblank_title(cls, value):
        if value is not None and not value.strip(): raise ValueError('Title cannot be blank')
        return value.strip() if value is not None else None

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
    event_id: str | None = None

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
