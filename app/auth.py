from contextlib import asynccontextmanager
import hashlib, hmac, json, time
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

def validate_init_data(init_data: str) -> dict:
    if not settings.bot_token:
        raise HTTPException(503, "Telegram authentication is not configured")
    try:
        values = dict(parse_qsl(init_data, keep_blank_values=True))
        received = values.pop("hash")
        auth_date = int(values.get("auth_date", "0"))
        if abs(time.time() - auth_date) > 86400:
            raise ValueError("initData expired")
        check = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        secret = hmac.new(b"WebAppData", settings.bot_token.encode(), hashlib.sha256).digest()
        calculated = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calculated, received):
            raise ValueError("invalid hash")
        user = json.loads(values["user"])
        return user
    except Exception as exc:
        raise HTTPException(401, "Invalid Telegram session") from exc

async def current_user(request: Request):
    init_data = request.headers.get("X-Telegram-Init-Data", "")
    if not init_data:
        raise HTTPException(401, "Open BeautySlot from Telegram to sign in")
    tg = validate_init_data(init_data)
    async with db_connection() as db:
        cur = await db.execute("SELECT * FROM users WHERE telegram_id=?", (tg["id"],))
        user = await cur.fetchone()
        if not user:
            ref = request.query_params.get("startapp", "")
            referred_by = None
            if ref.startswith("ref_") and ref[4:].isdigit():
                referred_by = int(ref[4:])
            cur = await db.execute("INSERT INTO users(telegram_id,username,full_name,referred_by) VALUES(?,?,?,?)", (tg["id"], tg.get("username"), (tg.get("first_name", "") + " " + tg.get("last_name", "")).strip(), referred_by))
            uid = cur.lastrowid
            if settings.trial_enabled and settings.trial_days:
                await db.execute("UPDATE users SET trial_used=1, subscription_until=datetime('now', ?) WHERE id=?", (f"+{settings.trial_days} days", uid))
            await db.commit()
            cur = await db.execute("SELECT * FROM users WHERE id=?", (uid,))
            user = await cur.fetchone()
        if user["is_blocked"]:
            raise HTTPException(403, "Account is disabled")
        return dict(user)

async def active_user(request: Request):
    user = await current_user(request)
    from datetime import datetime
    value = user.get("subscription_until")
    if not value:
        raise HTTPException(402, "Пробный период завершён. Оформите подписку через команду /plans в боте.")
    try:
        expires = datetime.fromisoformat(value)
        if expires <= datetime.now():
            raise HTTPException(402, "Подписка завершена. Оформите продление через команду /plans в боте.")
    except ValueError:
        raise HTTPException(503, "Не удалось проверить срок подписки. Обратитесь в поддержку.")
    return user
