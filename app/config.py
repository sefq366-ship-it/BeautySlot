import json
import os
from dataclasses import dataclass, field

@dataclass(frozen=True)
class Settings:
    bot_token: str = os.getenv("BOT_TOKEN", "").strip()
    bot_username: str = os.getenv("BOT_USERNAME", "BeautySlotRobot").strip().lstrip("@")
    webapp_url: str = os.getenv("WEBAPP_URL", "").strip()
    admin_ids: tuple = tuple(int(x.strip()) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit())
    db_path: str = os.getenv("DB_PATH", "data/beautyslot.db")
    backup_dir: str = os.getenv("BACKUP_DIR", "backups")
    backup_fernet_key: str = os.getenv("BACKUP_FERNET_KEY", "").strip()
    port: int = int(os.getenv("PORT", "8080"))
    trial_enabled: bool = os.getenv("TRIAL_ENABLED", "true").lower() == "true"
    trial_days: int = max(0, int(os.getenv("TRIAL_DAYS", "7")))
    referral_bonus_days: int = max(0, int(os.getenv("REFERRAL_BONUS_DAYS", "7")))
    prices: dict = field(default_factory=lambda: json.loads(os.getenv("SUBSCRIPTION_PRICES_JSON", '{"1":100,"3":270,"6":500,"12":900}')))
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    groq_api_key: str = os.getenv("GROQ_API_KEY", "").strip()
    groq_model: str = os.getenv("GROQ_MODEL", "openai/gpt-oss-20b").strip()
    tz_offset: int = int(os.getenv("TZ_OFFSET", "3"))
    default_tz_offset: int = int(os.getenv("DEFAULT_TZ_OFFSET", "3"))
    audit_enabled: bool = os.getenv("AUDIT_ENABLED", "true").lower() == "true"
    low_stock_notify: bool = os.getenv("LOW_STOCK_NOTIFY", "true").lower() == "true"

settings = Settings()
