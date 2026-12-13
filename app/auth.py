import hashlib
import hmac
import json
from typing import Any, Dict, Optional
from urllib.parse import parse_qsl
from fastapi import Header, HTTPException, Query
from app.config import settings


def verify_telegram_webapp_data(init_data: str, bot_token: str) -> Optional[Dict[str, Any]]:
    if not init_data or not bot_token:
        return None
    try:
        parsed = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = parsed.pop("hash", None)
        if not received_hash:
            return None

        data_check_string = "\n".join(
            f"{k}={v}" for k, v in sorted(parsed.items(), key=lambda x: x[0])
        )
        secret_key = hmac.new(b"WebAppData", bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated_hash = hmac.new(
            secret_key, data_check_string.encode("utf-8"), hashlib.sha256
        ).hexdigest()

        if not hmac.compare_digest(calculated_hash, received_hash):
            return None

        user_raw = parsed.get("user")
        if user_raw:
            parsed["user_obj"] = json.loads(user_raw)
        return parsed
    except Exception:
        return None


def extract_user_id(
    x_telegram_init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    x_admin_id: Optional[str] = Header(default=None, alias="X-Admin-Id"),
    admin_id: Optional[int] = Query(default=None),
) -> Optional[int]:
    if x_telegram_init_data:
        verified = verify_telegram_webapp_data(x_telegram_init_data, settings.BOT_TOKEN)
        if verified and isinstance(verified.get("user_obj"), dict):
            uid = verified["user_obj"].get("id")
            if uid:
                return int(uid)
        if not settings.BOT_TOKEN:
            parsed = dict(parse_qsl(x_telegram_init_data, keep_blank_values=True))
            if "user" in parsed:
                try:
                    return int(json.loads(parsed["user"]).get("id"))
                except Exception:
                    pass

    if x_admin_id and str(x_admin_id).strip().isdigit():
        return int(str(x_admin_id).strip())

    if admin_id:
        return int(admin_id)

    return None


def is_admin_user(user_id: Optional[int]) -> bool:
    if not user_id:
        return False
    admins = settings.admin_id_list
    if not admins:
        return True
    return int(user_id) in admins


async def require_admin(
    x_telegram_init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    x_admin_id: Optional[str] = Header(default=None, alias="X-Admin-Id"),
    admin_id: Optional[int] = Query(default=None),
) -> int:
    uid = extract_user_id(x_telegram_init_data, x_admin_id, admin_id)
    if not is_admin_user(uid):
        raise HTTPException(
            status_code=403,
            detail="Доступ запрещён. Убедитесь, что ваш Telegram ID добавлен в ADMIN_IDS.",
        )
    return uid or settings.primary_admin_id
