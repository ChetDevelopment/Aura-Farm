from dataclasses import dataclass
from datetime import datetime
from typing import Optional


@dataclass
class Account:
    id: Optional[int] = None
    username: str = ""
    password: str = ""
    email: str = ""
    platform: str = ""  # facebook, tiktok, youtube
    status: str = "Warm-up"  # Active, Suspended, Warm-up, Checkpoint, 2FA_Failed
    proxy_id: Optional[int] = None
    cookies: Optional[str] = None
    two_factor_secret: Optional[str] = None
    notes: Optional[str] = None
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    def is_active(self) -> bool:
        return self.status == "Active"

    def is_suspended(self) -> bool:
        return self.status == "Suspended"

    def is_warming_up(self) -> bool:
        return self.status == "Warm-up"

    def is_checkpoint(self) -> bool:
        return self.status == "Checkpoint"

    def has_2fa(self) -> bool:
        return bool(self.two_factor_secret)


@dataclass
class Proxy:
    id: Optional[int] = None
    ip: str = ""
    port: int = 0
    username: Optional[str] = None
    password: Optional[str] = None
    proxy_type: str = "Residential"  # Residential, Mobile, Datacenter
    assigned_account_id: Optional[int] = None
    is_active: bool = True
    created_at: Optional[str] = None
    updated_at: Optional[str] = None

    @property
    def url(self) -> str:
        auth = f"{self.username}:{self.password}@" if self.username else ""
        return f"http://{auth}{self.ip}:{self.port}"

    @property
    def socks5_url(self) -> str:
        auth = f"{self.username}:{self.password}@" if self.username else ""
        return f"socks5://{auth}{self.ip}:{self.port}"


@dataclass
class Session:
    id: Optional[int] = None
    account_id: int = 0
    cookies: Optional[str] = None
    local_storage: Optional[str] = None
    session_data: Optional[str] = None
    user_agent: Optional[str] = None
    created_at: Optional[str] = None
    expires_at: Optional[str] = None
