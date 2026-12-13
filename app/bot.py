from contextlib import asynccontextmanager
import logging
from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from app.auth import is_admin_telegram_id
from app.config import settings
from app.db import connect
from app.services import extend_subscription, send_backup_to_main_admin


@asynccontextmanager
async def db_connection():
    db = await connect()
    try:
        yield db
    finally:
        await db.close()


log = logging.getLogger("beautyslot.bot")
router = Router()


def build_router():
    return router


def user_menu_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    rows = []
    if settings.webapp_url:
        rows.append([KeyboardButton(text="📱 Открыть мини-апп", web_app=WebAppInfo(url=settings.webapp_url))])
    rows.append([KeyboardButton(text="👤 Профиль"), KeyboardButton(text="🎁 Реферальная система")])
    rows.append([KeyboardButton(text="💎 Подписка")])
    if is_admin_telegram_id(user_id):
        rows.append([KeyboardButton(text="🛡 Админ-панель"), KeyboardButton(text="🗄 Бэкап сейчас")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def subscription_keyboard() -> InlineKeyboardMarkup:
    rows = []
    for months, amount in settings.prices.items():
        rows.append([InlineKeyboardButton(text=f"{months} мес. — {amount} ⭐", callback_data=f"buy:{months}")])
    if settings.webapp_url:
        rows.append([InlineKeyboardButton(text="📱 Открыть мини-апп", web_app=WebAppInfo(url=settings.webapp_url))])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def sync_bot_commands(bot) -> None:
    try:
        await bot.set_my_commands(
            [BotCommand(command="start", description="Открыть меню мастера")],
            scope=BotCommandScopeAllPrivateChats(),
        )
        for admin_id in settings.admin_ids:
            await bot.set_my_commands(
                [
                    BotCommand(command="start", description="Меню мастера"),
                    BotCommand(command="admin", description="Админ-панель"),
                ],
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
    except Exception:
        log.exception("Failed to sync bot commands")


@router.message(CommandStart())
async def start(message: Message):
    try:
        args = (message.text or "").split(maxsplit=1)
        referred_by = None
        if len(args) > 1 and args[1].startswith("ref_") and args[1][4:].isdigit():
            ref_uid = int(args[1][4:])
            async with db_connection() as db:
                rcur = await db.execute("SELECT id, telegram_id FROM users WHERE id=?", (ref_uid,))
                rrow = await rcur.fetchone()
                if rrow and int(rrow["telegram_id"]) != message.from_user.id:
                    referred_by = int(rrow["id"])

        async with db_connection() as db:
            cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (message.from_user.id,))
            row = await cur.fetchone()
            if not row:
                cur = await db.execute(
                    "INSERT INTO users(telegram_id, username, full_name, referred_by) VALUES(?, ?, ?, ?)",
                    (
                        message.from_user.id,
                        message.from_user.username or "",
                        message.from_user.full_name or "",
                        referred_by,
                    ),
                )
                uid = cur.lastrowid
                if settings.trial_enabled and settings.trial_days:
                    await db.execute(
                        "UPDATE users SET trial_used=1, subscription_until=datetime('now', ?) WHERE id=?",
                        (f"+{int(settings.trial_days)} days", uid),
                    )
                await db.commit()

        await message.answer(
            "Добро пожаловать в <b>BeautySlot</b> — рабочее пространство мастера.\n"
            "Выберите нужный раздел в меню ниже:",
            reply_markup=user_menu_keyboard(message.from_user.id),
            parse_mode="HTML",
        )
    except Exception:
        log.exception("/start failed telegram_id=%s", message.from_user.id)
        await message.answer("Не удалось выполнить запуск. Попробуйте позже.")


@router.message(Command("admin"))
@router.message(F.text == "🛡 Админ-панель")
async def admin_cmd(message: Message):
    if not is_admin_telegram_id(message.from_user.id):
        await message.answer(
            "Этот раздел доступен только администратору.",
            reply_markup=user_menu_keyboard(message.from_user.id),
        )
        return

    async with db_connection() as db:
        stats = {}
        for tbl in ("users", "clients", "services", "appointments", "tickets", "beta_feedback"):
            cur = await db.execute(f"SELECT COUNT(*) AS n FROM {tbl}")
            stats[tbl] = (await cur.fetchone())["n"]

    kb = None
    if settings.webapp_url:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="📱 Открыть Mini App", web_app=WebAppInfo(url=settings.webapp_url))]]
        )
    await message.answer(
        f"🛡 <b>Админ-панель BeautySlot</b>\n\n"
        f"• Мастеров/пользователей: <b>{stats['users']}</b>\n"
        f"• Клиентов: <b>{stats['clients']}</b>\n"
        f"• Услуг: <b>{stats['services']}</b>\n"
        f"• Записей: <b>{stats['appointments']}</b>\n"
        f"• Обращений в поддержку: <b>{stats['tickets']}</b>\n"
        f"• Отчётов бета-теста: <b>{stats['beta_feedback']}</b>\n\n"
        f"Автобэкап БД отправляется главному админу каждые <b>{settings.backup_interval_hours} ч.</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.message(F.text == "🗄 Бэкап сейчас")
async def manual_backup_btn(message: Message, bot):
    if not is_admin_telegram_id(message.from_user.id):
        return
    path = await send_backup_to_main_admin(bot, reason=f"Ручной бэкап от админа {message.from_user.id}")
    if path:
        await message.answer("✅ Резервная копия базы отправлена главному администратору.")
    else:
        await message.answer("⚠️ Файл базы данных пока не создан.")


@router.message(F.text == "👤 Профиль")
async def profile_btn(message: Message):
    async with db_connection() as db:
        cur = await db.execute(
            "SELECT id, full_name, username, phone, specialty, work_schedule, subscription_until FROM users WHERE telegram_id=?",
            (message.from_user.id,),
        )
        u = await cur.fetchone()
        if not u:
            await message.answer("Нажмите /start для создания профиля.", reply_markup=user_menu_keyboard(message.from_user.id))
            return
        ccur = await db.execute("SELECT COUNT(*) AS n FROM clients WHERE owner_id=?", (u["id"],))
        clients_cnt = (await ccur.fetchone())["n"]
        acur = await db.execute("SELECT COUNT(*) AS n FROM appointments WHERE owner_id=? AND status='booked'", (u["id"],))
        appt_cnt = (await acur.fetchone())["n"]

    await message.answer(
        f"👤 <b>Профиль мастера</b>\n"
        f"Имя: <b>{u['full_name'] or 'Не указано'}</b>\n"
        f"Специализация: {u['specialty'] or 'Не указана'}\n"
        f"График: {u['work_schedule'] or 'Не указан'}\n"
        f"Телефон: {u['phone'] or 'Не указан'}\n"
        f"Подписка до: <b>{u['subscription_until'] or 'не активна'}</b>\n"
        f"Клиентов: <b>{clients_cnt}</b> · Активных записей: <b>{appt_cnt}</b>",
        reply_markup=user_menu_keyboard(message.from_user.id),
        parse_mode="HTML",
    )


@router.message(F.text == "🎁 Реферальная система")
async def referral_btn(message: Message):
    async with db_connection() as db:
        cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (message.from_user.id,))
        u = await cur.fetchone()
        if not u:
            await message.answer("Нажмите /start для получения реферальной ссылки.", reply_markup=user_menu_keyboard(message.from_user.id))
            return
        rcur = await db.execute("SELECT COUNT(*) AS n FROM users WHERE referred_by=?", (u["id"],))
        invited_cnt = (await rcur.fetchone())["n"]

    bot_user = settings.bot_username or (await message.bot.me()).username
    link = f"https://t.me/{bot_user}?start=ref_{u['id']}" if bot_user else f"ID пригласившего: {u['id']}"
    await message.answer(
        f"🎁 <b>Реферальная система</b>\n"
        f"За каждого приглашённого мастера, оформившего подписку, начисляется <b>+{settings.referral_bonus_days} дней</b>.\n"
        f"Приглашено пользователей: <b>{invited_cnt}</b>\n\n"
        f"Ваша ссылка:\n<code>{link}</code>",
        reply_markup=user_menu_keyboard(message.from_user.id),
        parse_mode="HTML",
    )


@router.message(F.text == "💎 Подписка")
@router.message(Command("plans"))
async def plans(message: Message):
    async with db_connection() as db:
        cur = await db.execute("SELECT subscription_until FROM users WHERE telegram_id=?", (message.from_user.id,))
        u = await cur.fetchone()
    sub_text = u["subscription_until"] if u and u["subscription_until"] else "не активна"
    if not settings.prices:
        await message.answer(f"Текущая подписка: <b>{sub_text}</b>. Тарифы временно недоступны.", parse_mode="HTML")
        return
    await message.answer(
        f"💎 <b>Подписка BeautySlot</b>\nТекущий статус / срок: <b>{sub_text}</b>\n\nВыберите период оплаты через Telegram Stars:",
        reply_markup=subscription_keyboard(),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("buy:"))
async def buy(callback):
    try:
        months = int(callback.data.split(":")[1])
        amount = int(settings.prices[str(months)])
        await callback.message.answer_invoice(
            title=f"BeautySlot — {months} мес.",
            description=f"Подписка BeautySlot на {months} мес.",
            payload=f"beautyslot:{callback.from_user.id}:{months}",
            currency="XTR",
            prices=[LabeledPrice(label=f"Подписка на {months} мес.", amount=amount)],
        )
        await callback.answer()
    except Exception:
        log.exception("Invoice creation failed telegram_id=%s", callback.from_user.id)
        await callback.answer("Не удалось создать счёт", show_alert=True)


@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    await query.answer(
        ok=query.invoice_payload.startswith(f"beautyslot:{query.from_user.id}:"),
        error_message="Некорректный счёт",
    )


@router.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    try:
        parts = payment.invoice_payload.split(":")
        if len(parts) != 3 or parts[0] != "beautyslot" or int(parts[1]) != message.from_user.id:
            log.error("Invalid payment payload telegram_id=%s", message.from_user.id)
            return
        months = int(parts[2])
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id, referred_by, referral_rewarded FROM users WHERE telegram_id=?",
                (message.from_user.id,),
            )
            user = await cur.fetchone()
            if not user:
                await message.answer("Платёж получен, но профиль не найден. Обратитесь в поддержку.")
                return
            cur = await db.execute(
                "INSERT OR IGNORE INTO payments(owner_id, telegram_charge_id, amount, currency, months) VALUES(?, ?, ?, ?, ?)",
                (user["id"], payment.telegram_payment_charge_id, payment.total_amount, payment.currency, months),
            )
            inserted = cur.rowcount > 0
            await db.commit()

        if inserted:
            new_until = await extend_subscription(user["id"], months=months)
            if user["referred_by"] and not user["referral_rewarded"] and settings.referral_bonus_days:
                async with db_connection() as db:
                    await db.execute(
                        "UPDATE users SET referral_rewarded=1 WHERE id=? AND referral_rewarded=0",
                        (user["id"],),
                    )
                    await db.commit()
                await extend_subscription(user["referred_by"], days=int(settings.referral_bonus_days))
                await extend_subscription(user["id"], days=int(settings.referral_bonus_days))
            await message.answer(
                f"✅ Оплата прошла успешно! Подписка активна до <b>{new_until}</b>.",
                reply_markup=user_menu_keyboard(message.from_user.id),
                parse_mode="HTML",
            )
        else:
            await message.answer("Этот платёж уже был обработан.")
    except Exception:
        log.exception("Successful payment processing failed telegram_id=%s", message.from_user.id)
        await message.answer("Платёж получен. Если подписка не активировалась, обратитесь в поддержку.")