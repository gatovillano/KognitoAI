from datetime import datetime
from typing import List, Optional
from pydantic import BaseModel, EmailStr


class EmailConfigBase(BaseModel):
    label: str = "Principal"
    color: str = "#6366f1"
    is_default: bool = False
    provider: str = "custom"
    imap_server: Optional[str] = None
    imap_port: Optional[int] = 993
    imap_ssl: bool = True
    imap_user: Optional[str] = None
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = 465
    smtp_ssl: bool = True
    smtp_user: Optional[str] = None


class EmailConfigCreate(EmailConfigBase):
    imap_password: Optional[str] = None
    smtp_password: Optional[str] = None
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    allow_agent_autonomous_send: bool = False


class EmailConfigUpdate(BaseModel):
    label: Optional[str] = None
    color: Optional[str] = None
    is_default: Optional[bool] = None
    provider: Optional[str] = None
    imap_server: Optional[str] = None
    imap_port: Optional[int] = None
    imap_ssl: Optional[bool] = None
    imap_user: Optional[str] = None
    smtp_server: Optional[str] = None
    smtp_port: Optional[int] = None
    smtp_ssl: Optional[bool] = None
    smtp_user: Optional[str] = None
    imap_password: Optional[str] = None
    smtp_password: Optional[str] = None
    google_client_id: Optional[str] = None
    google_client_secret: Optional[str] = None
    allow_agent_autonomous_send: Optional[bool] = None


class EmailConfigResponse(EmailConfigBase):
    id: str
    has_imap_password: bool
    has_smtp_password: bool
    has_google_oauth: bool
    google_client_id: Optional[str] = None
    allow_agent_autonomous_send: bool = False
    autonomous_send_authorized_at: Optional[datetime] = None

    class Config:
        from_attributes = True


class EmailConfigsListResponse(BaseModel):
    configs: List[EmailConfigResponse]


class EmailSendRequest(BaseModel):
    to_email: EmailStr
    cc_emails: Optional[List[EmailStr]] = []
    subject: str
    body: str
    config_id: Optional[str] = None


class AIDraftRequest(BaseModel):
    original_email_uid: Optional[str] = None
    instructions: str
    original_subject: Optional[str] = None
    original_body: Optional[str] = None
