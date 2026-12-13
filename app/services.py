import os
import re
import secrets
import string
from datetime import datetime
from typing import Dict, Optional
from urllib.parse import quote
from aiogram import Bot
from aiogram.types import FSInputFile
from app.config import settings
from app.db import create_sqlite_backup_sync, get_db


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 11 and digits.startswith("8"):
        digits = "7" + digits[1:]
    elif len(digits) == 10:
        digits = "7" + digits
    return digits


def build_messenger_links(phone: str, telegram_username: str = "", client_name: str = "") -> Dict[str, str]:
    digits = normalize_phone(phone)
    e164 = f"+{digits}" if digits else ""
    greeting = quote(f"Здравствуйте{', ' + client_name if client_name else ''}! Напоминаем о записи в студию красоты.")

    clean_tg = (telegram_username or "").strip().lstrip("@")
    if clean_tg:
        tg_link = f"https://t.me/{clean_tg}"
    elif e164:
        tg_link = f"https://t.me/{e164}"
    else:
        tg_link = ""

    wa_link = f"https://wa.me/{digits}?text={greeting}" if digits else ""
    max_link = f"https://max.ru/u/{e164}" if e164 else ""
    sms_link = f"sms:{e164}?body={greeting}" if e164 else ""

    return {
        "phone_normalized": e164,
        "max": max_link,
        "telegram": tg_link,
        "whatsapp": wa_link,
        "sms": sms_link,
    }


def generate_promo_code(telegram_id: int) -> str:
    suffix = "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(4))
    tail = str(telegram_id)[-4:] if telegram_id else "0000"
    return f"BEAUTY-{tail}-{suffix}"


async def ensure_user_profile(telegram_id: int, username: str = "", full_name: str = "") -> dict:
    db = await get_db()
    try:
        cur = await db.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        row = await cur.fetchone()
        if row:
            if (username and row["username"] != username) or (full_name and row["full_name"] != full_name):
                await db.execute(
                    "UPDATE users SET username = COALESCE(NULLIF(?, ''), username), full_name = COALESCE(NULLIF(?, ''), full_name) WHERE telegram_id = ?",
                    (username, full_name, telegram_id),
                )
                await db.commit()
                cur = await db.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
                row = await cur.fetchone()
            return dict(row)

        code = generate_promo_code(telegram_id)
        await db.execute(
            "INSERT INTO users (telegram_id, username, full_name, referral_code, discount_balance, referrals_count) VALUES (?, ?, ?, ?, 0, 0)",
            (telegram_id, username or "", full_name or "", code),
        )
        await db.commit()
        cur = await db.execute("SELECT * FROM users WHERE telegram_id = ?", (telegram_id,))
        return dict(await cur.fetchone())
    finally:
        await db.close()


async def apply_promo_code(
    promo_code: str,
    invitee_telegram_id: Optional[int] = None,
    invitee_phone: str = "",
) -> Dict:
    code = (promo_code or "").strip().upper()
    if not code:
        return {"valid": False, "message": "Промокод не указан."}

    db = await get_db()
    try:
        cur = await db.execute("SELECT * FROM users WHERE UPPER(referral_code) = ?", (code,))
        inviter = await cur.fetchone()
        if not inviter:
            return {"valid": False, "message": "Промокод не найден."}

        if invitee_telegram_id and int(inviter["telegram_id"]) == int(invitee_telegram_id):
            return {"valid": False, "message": "Нельзя использовать собственный промокод."}

        inviter_disc = settings.REFERRAL_INVITER_DISCOUNT
        invitee_disc = settings.REFERRAL_INVITEE_DISCOUNT

        if invitee_telegram_id:
            cur_u = await db.execute("SELECT * FROM users WHERE telegram_id = ?", (invitee_telegram_id,))
            invitee_row = await cur_u.fetchone()
            if invitee_row and invitee_row["referred_by"]:
                return {
                    "valid": True,
                    "already_applied": True,
                    "discount": invitee_disc,
                    "message": f"Промокод уже был активирован ранее. Ваша скидка: {invitee_disc}%.",
                }
            if invitee_row:
                await db.execute(
                    "UPDATE users SET referred_by = ?, discount_balance = MAX(discount_balance, ?) WHERE telegram_id = ?",
                    (inviter["telegram_id"], invitee_disc, invitee_telegram_id),
                )

        await db.execute(
            "UPDATE users SET referrals_count = referrals_count + 1, discount_balance = discount_balance + ? WHERE telegram_id = ?",
            (inviter_disc, inviter["telegram_id"]),
        )
        await db.execute(
            "INSERT INTO referral_usages (inviter_telegram_id, invitee_telegram_id, invitee_phone, promo_code, inviter_discount, invitee_discount) VALUES (?, ?, ?, ?, ?, ?)",
            (inviter["telegram_id"], invitee_telegram_id, invitee_phone, code, inviter_disc, invitee_disc),
        )
        await db.commit()
        return {
            "valid": True,
            "promo_code": code,
            "inviter_id": inviter["telegram_id"],
            "inviter_discount": inviter_disc,
            "invitee_discount": invitee_disc,
            "message": f"Промокод {code} применён! Скидка нового клиента: {invitee_disc}%, бонус пригласившему: +{inviter_disc}%.",
        }
    finally:
        await db.close()


async def run_backup_and_send_to_main_admin(bot: Optional[Bot], reason: str = "Плановый бэкап (каждые 6 часов)") -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_filename = f"beautyslot_backup_{timestamp}.db"
    backup_path = os.path.join(settings.BACKUP_DIR, backup_filename)
    create_sqlite_backup_sync(backup_path)

    try:
        files = sorted(
            [os.path.join(settings.BACKUP_DIR, f) for f in os.listdir(settings.BACKUP_DIR) if f.endswith(".db")]
        )
        for old_file in files[:-28]:
            os.remove(old_file)
    except Exception:
        pass

    main_admin_id = settings.primary_admin_id
    if bot and main_admin_id:
        try:
            doc = FSInputFile(backup_path, filename=backup_filename)
            caption = (
                f"🗄 <b>Резервная копия базы данных BEAUTYSLOT</b>\n"
                f"Причина: {reason}\n"
                f"Время: {datetime.now().strftime('%d.%m.%Y %H:%M:%S')}"
            )
            await bot.send_document(chat_id=main_admin_id, document=doc, caption=caption, parse_mode="HTML")
        except Exception as e:
            print(f"[BACKUP SEND ERROR] Failed to send backup to {main_admin_id}: {e}")

    return backup_path
