"""Reminder delivery: notify the master in Telegram; the master sends manually."""
import asyncio
import logging
from urllib.parse import quote
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
from app.db import connect

log = logging.getLogger('beautyslot.notifications')


def contact_url(channel: str, value: str, message: str):
    body = quote(message)
    value = (value or '').strip()
    if channel == 'max' and value.startswith(('https://', 'http://')):
        return value
    if channel == 'telegram':
        username = value.lstrip('@')
        if username and not username.isdigit():
            return f'https://t.me/{username}?text={body}'
    elif channel == 'whatsapp':
        phone = ''.join(ch for ch in value if ch.isdigit())
        if phone:
            return f'https://wa.me/{phone}?text={body}'
    elif channel == 'sms':
        phone = ''.join(ch for ch in value if ch.isdigit() or ch == '+')
        if phone:
            return f'sms:{phone}?body={body}'
    # MAX deeplink format depends on a verified MAX integration/contact identifier.
    return None


async def dispatch_due_reminders(bot):
    if bot is None:
        return
    db = await connect()
    try:
        cur = await db.execute("""SELECT r.id,r.owner_id,r.appointment_id,r.channel,r.message,
            u.telegram_id,a.status,c.name FROM reminders r
            JOIN users u ON u.id=r.owner_id JOIN appointments a ON a.id=r.appointment_id
            JOIN clients c ON c.id=a.client_id
            WHERE r.status='pending' AND r.remind_at<=datetime('now') ORDER BY r.remind_at LIMIT 100""")
        rows = await cur.fetchall()
        for row in rows:
            try:
                if row['status'] != 'booked':
                    await db.execute(
                        "UPDATE reminders SET status='cancelled' WHERE id=?",
                        (row['id'],),
                    )
                    continue
                cur = await db.execute(
                    'SELECT value FROM client_contacts WHERE client_id='
                    '(SELECT client_id FROM appointments WHERE id=?) AND channel=?',
                    (row['appointment_id'], row['channel']),
                )
                contact = await cur.fetchone()
                url = contact_url(row['channel'], contact['value'], row['message']) if contact else None
                if not url:
                    await db.execute(
                        "UPDATE reminders SET status='failed',error=? WHERE id=?",
                        ('Нет поддерживаемого контакта клиента для выбранного канала', row['id']),
                    )
                    continue
                keyboard = InlineKeyboardMarkup(
                    inline_keyboard=[[
                        InlineKeyboardButton(
                            text=f'Открыть {row["channel"]} и отправить',
                            url=url,
                        )
                    ]]
                )
                await bot.send_message(
                    row['telegram_id'],
                    f"⏰ Напоминание клиенту: {row['name']}\n\n{row['message']}\n\n"
                    f"Проверьте текст и отправьте его вручную. Для MAX текст нужно скопировать в открывшийся чат.",
                    reply_markup=keyboard,
                )
                await db.execute(
                    "UPDATE reminders SET status='sent',sent_at=CURRENT_TIMESTAMP WHERE id=?",
                    (row['id'],),
                )
            except Exception as exc:
                log.exception('Reminder failed id=%s', row['id'])
                await db.execute(
                    "UPDATE reminders SET status='failed',error=? WHERE id=?",
                    (str(exc)[:500], row['id']),
                )
        await db.commit()
    finally:
        await db.close()


async def reminder_loop(bot):
    while True:
        try:
            await dispatch_due_reminders(bot)
        except Exception:
            log.exception('Reminder scheduler cycle failed')
        await asyncio.sleep(30)
