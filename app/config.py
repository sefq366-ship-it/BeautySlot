import os
from typing import List
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    BOT_TOKEN: str = ""
    ADMIN_IDS: str = ""
    MAIN_ADMIN_ID: int = 0
    WEBAPP_URL: str = "http://localhost:8000"
    HOST: str = "0.0.0.0"
    PORT: int = 8000
    DB_PATH: str = "data/beautyslot.db"
    BACKUP_DIR: str = "backups"
    BACKUP_INTERVAL_HOURS: int = 6
    REFERRAL_INVITER_DISCOUNT: int = 15
    REFERRAL_INVITEE_DISCOUNT: int = 10

    @property
    def admin_id_list(self) -> List[int]:
        ids: List[int] = []
        for raw in self.ADMIN_IDS.split(","):
            raw = raw.strip()
            if raw.isdigit():
                ids.append(int(raw))
        if self.MAIN_ADMIN_ID and self.MAIN_ADMIN_ID not in ids:
            ids.insert(0, self.MAIN_ADMIN_ID)
        return ids

    @property
    def primary_admin_id(self) -> int:
        if self.MAIN_ADMIN_ID:
            return self.MAIN_ADMIN_ID
        ids = self.admin_id_list
        return ids[0] if ids else 0


settings = Settings()
os.makedirs(os.path.dirname(settings.DB_PATH) or ".", exist_ok=True)
os.makedirs(settings.BACKUP_DIR, exist_ok=True)
