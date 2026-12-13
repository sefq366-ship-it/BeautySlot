from contextlib import asynccontextmanager
from datetime import datetime
import os
import re
from typing import Dict, Optional
from urllib.parse import quote
from aiogram import Bot
from aiogram.types import FSInputFile
from app.config import settings
from app.db import connect, create_sqlite_backup_sync, extend_subscription_db


@asynccontextmanager
async def get_db():
    """Контекстный менеджер подключения к БД."""
    db = await connect()
    try:
        yield db
    finally:
        await db.close()


def normalize_phone_digits(phone: str) -> str:
    """Нормализует номер телефона к цифрам (РФ 8/10 цифр -> 7...)."""
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return digits


def build_messenger_links(phone: str, client_name: str = "") -> Dict[str, str]:
    """Формирует быстрые ссылки для связи с клиентом в мессенджерах и по SMS."""
    digits = normalize_phone_digits(phone)
    if not digits:
        return {
            "phone_e164": "",
            "max": "",
            "telegram": "",
            "whatsapp": "",
            "sms": "",
        }
    e164 = f"+{digits}"
    text = quote(f"Здравствуйте{', ' + client_name.strip() if client_name and client_name.strip() else ''}!")
    return {
        "phone_e164": e164,
        "max": f"https://max.ru/u/{e164}",
        "telegram": f"https://t.me/{e164}",
        "whatsapp": f"https://wa.me/{digits}?text={text}",
        "sms": f"sms:{e164}?body={text}",
    }


async def extend_subscription(user_id: int, months: int = 0, days: int = 0) -> str:
    """Продлевает подписку пользователя в БД."""
    return await extend_subscription_db(user_id=user_id, months=months, days=days)


async def send_backup_to_main_admin(bot: Optional[Bot], reason: str = "Автобэкап каждые 6 часов") -> Optional[str]:
    """Создаёт резервную копию SQLite и отправляет её главному администратору."""
    if not os.path.exists(settings.db_path):
        return None
    backup_file = create_sqlite_backup_sync()
    admin_id = settings.primary_admin_id
    if bot and admin_id:
        try:
            doc = FSInputFile(backup_file, filename="os.path.basename(backup_file))
            caption = (
                f"🗄 <b>Резервная копия базы BeautySlot</b>\n"
                f"Причина: {reason}\n"
                f"Дата (UTC): {datetime.utcnow().strftime('%d.%m.%Y %H:%M:%S')}"
            )
            await bot.send_document(chat_id=admin_id, document=doc, caption=caption, parse_mode="HTML")
        except Exception as exc:
            print(f"[BACKUP SEND ERROR] {exc}")
    return backup_file"
