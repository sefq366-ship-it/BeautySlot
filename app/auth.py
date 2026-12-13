from contextlib import asynccontextmanager
from datetime import datetime
import hashlib
import hmac
import json
import time
from typing import Optional
from urllib.parse import parse_qsl
from fastapi import HTTPException, Request
from app.config import settings
from app.db import connect


@asynccontextmanager
async def db_connection():
    db = await connect()
    try:
        yield db
    finally:
        await db.close()


def is_admin_telegram_id(telegram_id: Optional[int]) -> bool:
    if not telegram_id:
        return False
    return int(telegram_id) in settings.admin_ids


def validate_init_data(init_data: str) -> dict:
    if not settings.bot_token:
        raise HTTPException(503, "Telegram authentication is not configured")
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received_hash = values.pop("hash")
        auth_date = int(values.get("auth_date", "0"))
        if abs(time.time() - auth_date) > 86400:
            raise ValueError("initData expired")
        check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        secret = hmac.new(b"WebAppData", settings.bot_token.encode("utf-8"), hashlib.sha256).digest()
        calculated = hmac.new(secret, check.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received_hash):
            raise ValueError("invalid hash")
        user_raw = values.get("user")
        if not user_raw:
            raise ValueError("missing user")
        user = json.loads(user_raw)
        if not isinstance(user, dict) or "id" not in user:
            raise ValueError("invalid user payload")
        return user
    except Exception as exc:
        raise HTTPException(401, "Invalid Telegram session") from exc


async def current_user(request: Request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data:
        raise HTTPException(401, "Open BeautySlot from Telegram to sign in")
    tg = validate_init_data(init_data)
    tg_id = int(tg["id"])
    full_name = (str(tg.get("first_name", "")) + " " + str(tg.get("last_name", ""))).strip()
    username = str(tg.get("username") or "")

    async with db_connection() as db:
        cur = await db.execute("SELECT * FROM users WHERE telegram_id=?", (tg_id,))
        user = await cur.fetchone()
        if not user:
            ref = request.query_params.get("startapp", "")
            referred_by = None
            if ref.startswith("ref_") and ref[4:].isdigit():
                ref_uid = int(ref[4:])
                rcur = await db.execute("SELECT id, telegram_id FROM users WHERE id=?", (ref_uid,))
                rrow = await rcur.fetchone()
                if rrow and int(rrow["telegram_id"]) != tg_id:
                    referred_by = int(rrow["id"])

            await db.execute(
                "INSERT INTO users(telegram_id, username, full_name, referred_by) VALUES(?, ?, ?, ?)",
                (tg_id, username, full_name, referred_by),
            )
            cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (tg_id,))
            uid = (await cur.fetchone())["id"]
            if settings.trial_enabled and settings.trial_days:
                await db.execute(
                    "UPDATE users SET trial_used=1, subscription_until=datetime('now', ?) WHERE id=?",
                    (f"+{int(settings.trial_days)} days", uid),
                )
            await db.commit()
            cur = await db.execute("SELECT * FROM users WHERE id=?", (uid,))
            user = await cur.fetchone()

        if user["is_blocked"]:
            raise HTTPException(403, "Account is disabled")
        return dict(user)


async def active_user(request: Request):
    user = await current_user(request)
    if is_admin_telegram_id(user.get("telegram_id")):
        return user
    value = user.get("subscription_until")
    if not value:
        raise HTTPException(402, "Пробный период завершён. Оформите подписку в разделе «Профиль и подписка» или в боте.")
    try:
        cleaned = str(value).replace("Z", "+00:00")
        expires = datetime.fromisoformat(cleaned)
        if expires.tzinfo is not None:
            expires = expires.replace(tzinfo=None)
        if expires <= datetime.utcnow():
            raise HTTPException(402, "Подписка завершена. Оформите продление в разделе «Профиль и подписка» или в боте.")
    except HTTPException:
        raise
    except ValueError:
        raise HTTPException(503, "Не удалось проверить срок подписки. Обратитесь в поддержку.")
    return user


async def require_admin(request: Request):
    user = await current_user(request)
    if not is_admin_telegram_id(user.get("telegram_id")):
        raise HTTPException(403, "Доступ разрешён только администратору")
    return user