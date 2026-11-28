from pathlib import Path
from zoneinfo import ZoneInfo
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', extra='ignore')
    timezone: str = 'America/New_York'
    public_origin: str = 'http://localhost:8080'
    vikunja_url: str = 'http://vikunja:3456'
    vikunja_public_url: str = 'http://localhost:8081'
    vikunja_token: str = Field(min_length=20)
    radicale_url: str = 'http://radicale:5232'
    calendar_user: str = 'progress'
    calendar_password: str = Field(min_length=16)
    calendar_paths: str = '/progress/personal/,/progress/work-sessions/'
    work_calendar_path: str = '/progress/work-sessions/'
    inbox_project: int = 1
    metadata_path: str = '/data/metadata.sqlite'
    dashboard_user: str = 'progress'
    dashboard_password_hash: str = Field(pattern=r'^\$2[aby]\$[0-9]{2}\$[./A-Za-z0-9]{53}$')
    api_read_token: str = Field(min_length=32)
    api_write_token: str = Field(min_length=32)
    work_start: int = Field(default=9, ge=0, le=23)
    work_end: int = Field(default=17, ge=1, le=24)
    buffer_minutes: int = Field(default=0, ge=0, le=120)
    static_path: str = '/app/static'

    @model_validator(mode='after')
    def valid(self):
        ZoneInfo(self.timezone)
        if self.work_start >= self.work_end:
            raise ValueError('WORK_START must be before WORK_END')
        paths = self.calendar_paths.split(',')
        if self.work_calendar_path not in paths:
            raise ValueError('Work Sessions must be included in CALENDAR_PATHS')
        for path in paths:
            if not path.startswith(f'/{self.calendar_user}/') or '..' in path or not path.endswith('/'):
                raise ValueError('Calendar paths must be absolute collection paths owned by CALENDAR_USER')
        if self.api_read_token == self.api_write_token:
            raise ValueError('Read and write credentials must differ')
        return self
