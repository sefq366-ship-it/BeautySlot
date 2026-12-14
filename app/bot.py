from contextlib import asynccontextmanager
import logging
from aiogram import Router, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, LabeledPrice, PreCheckoutQuery, WebAppInfo
from app.config import settings
from app.db import connect
from app.services import extend_subscription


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

def app_keyboard(user_id=None):
    if not settings.webapp_url: return None
    rows = [[InlineKeyboardButton(text="Открыть BeautySlot", web_app=WebAppInfo(url=settings.webapp_url))]]
    if user_id in settings.admin_ids:
        rows.append([InlineKeyboardButton(text="Администрирование BeautySlot", web_app=WebAppInfo(url=settings.webapp_url + "?startapp=admin"))])
    rows.append([InlineKeyboardButton(text="Тарифы и подписка", callback_data="show:plans"), InlineKeyboardButton(text="Поддержка", callback_data="show:support")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

@router.message(CommandStart())
async def start(message: Message):
    try:
        args = (message.text or "").split(maxsplit=1)
        if len(args) > 1 and args[1].startswith("ref_") and args[1][4:].isdigit():
            ref_id = int(args[1][4:])
        else: ref_id = None
        async with db_connection() as db:
            cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (message.from_user.id,)); row = await cur.fetchone()
            if not row:
                cur = await db.execute("INSERT INTO users(telegram_id,username,full_name,referred_by) VALUES(?,?,?,?)", (message.from_user.id, message.from_user.username, message.from_user.full_name, ref_id))
                uid = cur.lastrowid
                if settings.trial_enabled and settings.trial_days:
                    await db.execute("UPDATE users SET trial_used=1,subscription_until=datetime('now',?) WHERE id=?", (f"+{settings.trial_days} days", uid))
                await db.commit()
        await message.answer("Добро пожаловать в <b>BeautySlot</b>! Управляйте клиентами, услугами и записями в одном месте.", reply_markup=app_keyboard(message.from_user.id))
    except Exception:
        log.exception("/start failed telegram_id=%s", message.from_user.id)
        await message.answer("Не удалось выполнить запуск. Попробуйте позже.")

@router.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer("Команды:\n/start — открыть BeautySlot\n/plans — тарифы\n/paysupport — помощь по оплате")

@router.message(Command("paysupport"))
async def paysupport(message: Message):
    await message.answer("По вопросам оплаты напишите в службу поддержки BeautySlot. Укажите дату платежа и проблему. Не отправляйте данные банковских карт.")

@router.message(Command("plans"))
async def plans(message: Message):
    if not settings.prices:
        await message.answer("Тарифы временно недоступны."); return
    rows = []
    for months, amount in settings.prices.items():
        rows.append([InlineKeyboardButton(text=f"{months} мес. — {amount} ⭐", callback_data=f"buy:{months}")])
    await message.answer("Выберите подписку. Оплата производится Telegram Stars.", reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@router.callback_query(F.data == "show:plans")
async def show_plans(callback):
    await plans(callback.message)
    await callback.answer()

@router.callback_query(F.data == "show:support")
async def show_support(callback):
    await paysupport(callback.message)
    await callback.answer()

@router.callback_query(F.data.startswith("buy:"))
async def buy(callback):
    try:
        months = int(callback.data.split(":")[1])
        amount = int(settings.prices[str(months)])
        await callback.message.answer_invoice(title=f"BeautySlot — {months} мес.", description=f"Подписка BeautySlot на {months} месяцев", payload=f"beautyslot:{callback.from_user.id}:{months}", currency="XTR", prices=[LabeledPrice(label=f"Подписка на {months} месяцев", amount=amount)])
        await callback.answer()
    except Exception:
        log.exception("Invoice creation failed telegram_id=%s", callback.from_user.id)
        await callback.answer("Не удалось создать счёт", show_alert=True)

@router.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    await query.answer(ok=query.invoice_payload.startswith(f"beautyslot:{query.from_user.id}:"), error_message="Некорректный счёт")

@router.message(F.successful_payment)
async def successful_payment(message: Message):
    payment = message.successful_payment
    try:
        parts = payment.invoice_payload.split(":")
        if len(parts) != 3 or parts[0] != "beautyslot" or int(parts[1]) != message.from_user.id:
            log.error("Invalid payment payload telegram_id=%s", message.from_user.id); return
        months = int(parts[2])
        async with db_connection() as db:
            cur = await db.execute("SELECT id,referred_by,referral_rewarded FROM users WHERE telegram_id=?", (message.from_user.id,)); user = await cur.fetchone()
            if not user:
                await message.answer("Платёж получен, но профиль не найден. Обратитесь в поддержку."); return
            cur = await db.execute("INSERT OR IGNORE INTO payments(owner_id,telegram_charge_id,amount,currency,months) VALUES(?,?,?,?,?)", (user["id"], payment.telegram_payment_charge_id, payment.total_amount, payment.currency, months))
            inserted = cur.rowcount > 0
            await db.commit()
        if inserted:
            await extend_subscription(user["id"], months)
            if user["referred_by"] and not user["referral_rewarded"] and settings.referral_bonus_days:
                async with db_connection() as db:
                    await db.execute("UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) ELSE datetime('now', ?) END WHERE id=?", (f"+{settings.referral_bonus_days} days", f"+{settings.referral_bonus_days} days", user["referred_by"]))
                    await db.execute("UPDATE users SET referral_rewarded=1 WHERE id=? AND referral_rewarded=0", (user["id"],)); await db.commit()
                await extend_subscription(user["id"], settings.referral_bonus_days)
            await message.answer("Оплата прошла успешно! Подписка активирована.")
        else:
            await message.answer("Этот платёж уже был обработан.")
    except Exception:
        log.exception("Successful payment processing failed telegram_id=%s", message.from_user.id)
        await message.answer("Платёж получен. Если подписка не активировалась, обратитесь в /paysupport.")
