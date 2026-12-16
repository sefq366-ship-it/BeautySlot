from contextlib import asynccontextmanager
import json
import logging
from datetime import datetime, timedelta
from aiogram import Router, F, Bot
from aiogram.filters import CommandStart, Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    LabeledPrice,
    PreCheckoutQuery,
    WebAppInfo,
    ReplyKeyboardRemove,
)
from app.config import settings
from app.db import connect
from app.services import extend_subscription, get_prices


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


def is_admin(uid) -> bool:
    return uid in settings.admin_ids


def app_keyboard(user_id=None):
    rows = []
    if settings.webapp_url:
        rows.append([
            InlineKeyboardButton(
                text="✨ Открыть BeautySlot",
                web_app=WebAppInfo(url=settings.webapp_url),
            )
        ])
    rows.append([InlineKeyboardButton(text="👥 Ваши клиенты", callback_data="ref:list")])
    if is_admin(user_id):
        rows.append([InlineKeyboardButton(text="🛠 Админ-панель", callback_data="adm:menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


async def send_invoice_for_months(message: Message, months: int):
    async with db_connection() as db:
        prices = await get_prices(db)
    amount = prices.get(str(months))
    if not amount:
        await message.answer("Этот тариф недоступен.")
        return
    await message.answer_invoice(
        title=f"BeautySlot — {months} мес.",
        description=f"Подписка BeautySlot на {months} месяцев",
        payload=f"beautyslot:{message.from_user.id}:{months}",
        currency="XTR",
        prices=[LabeledPrice(label=f"Подписка на {months} месяцев", amount=int(amount))],
    )


@router.message(CommandStart())
async def start(message: Message):
    await message.answer("Обновляю меню…", reply_markup=ReplyKeyboardRemove())
    try:
        args = (message.text or "").split(maxsplit=1)
        ref_id = (
            int(args[1][4:])
            if len(args) > 1 and args[1].startswith("ref_") and args[1][4:].isdigit()
            else None
        )
        buy_months = (
            int(args[1][4:])
            if len(args) > 1 and args[1].startswith("buy_") and args[1][4:].isdigit()
            else None
        )
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM users WHERE telegram_id=?", (message.from_user.id,)
            )
            row = await cur.fetchone()
            if not row:
                cur = await db.execute(
                    "INSERT INTO users(telegram_id,username,full_name,referred_by,avatar_url) VALUES(?,?,?,?,?)",
                    (
                        message.from_user.id,
                        message.from_user.username,
                        message.from_user.full_name,
                        ref_id,
                        "",
                    ),
                )
                uid = cur.lastrowid
                if settings.trial_enabled and settings.trial_days:
                    await db.execute(
                        "UPDATE users SET trial_used=1,subscription_until=datetime('now',?) WHERE id=?",
                        (f"+{settings.trial_days} days", uid),
                    )
                if ref_id:
                    try:
                        await db.execute(
                            "INSERT OR IGNORE INTO referrals(referrer_id,referred_id,status) VALUES(?,?,?)",
                            (ref_id, uid, "registered"),
                        )
                    except Exception:
                        pass
                await db.commit()
        if buy_months:
            await send_invoice_for_months(message, buy_months)
            return
        text = (
            "✨ <b>Добро пожаловать в BeautySlot!</b>\n\n"
            "💅 Ваша студия красоты — теперь в Telegram:\n"
            "▫️ 👥 база клиентов и история записей\n"
            "▫️ 📅 расписание без накладок\n"
            "▫️ ⏰ напоминания вам и клиентам\n"
            "▫️ 📊 аналитика и расходники\n\n"
            f"🆔 Ваш Telegram ID: <code>{message.from_user.id}</code>\n\n"
            "👇 Нажмите кнопку ниже, чтобы открыть приложение"
        )
        await message.answer(text, reply_markup=app_keyboard(message.from_user.id))
    except Exception:
        log.exception("/start failed telegram_id=%s", message.from_user.id)
        await message.answer("Не удалось выполнить запуск. Попробуйте позже.")


@router.message(Command("id"))
async def id_cmd(message: Message):
    async with db_connection() as db:
        cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (message.from_user.id,))
        row = await cur.fetchone()
    uid = row["id"] if row else "не зарегистрирован"
    await message.answer(
        f"🆔 Ваш Telegram ID: <code>{message.from_user.id}</code>\n"
        f"BeautySlot ID: <b>{uid}</b>"
    )


@router.message(Command("ref"))
async def ref_cmd(message: Message):
    async with db_connection() as db:
        cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (message.from_user.id,))
        row = await cur.fetchone()
        if not row:
            await message.answer("Сначала отправьте /start")
            return
        uid = row["id"]
        cur = await db.execute(
            "SELECT COUNT(*) n FROM referrals WHERE referrer_id=? AND status='activated'",
            (uid,),
        )
        activated = (await cur.fetchone())["n"]
        cur = await db.execute(
            "SELECT COUNT(*) n FROM spin_credits WHERE user_id=? AND used=0", (uid,)
        )
        spins = (await cur.fetchone())["n"]
    link = f"https://t.me/{settings.bot_username}?start=ref_{uid}"
    await message.answer(
        "🎁 <b>Реферальная система</b>\n\n"
        f"Ваша ссылка:\n<code>{link}</code>\n\n"
        f"Подтверждённых друзей: <b>{activated}</b>\n"
        f"Доступных прокрутов: <b>{spins}</b>"
    )


@router.callback_query(F.data == "ref:list")
async def ref_list(cb: CallbackQuery):
    async with db_connection() as db:
        cur = await db.execute("SELECT id FROM users WHERE telegram_id=?", (cb.from_user.id,))
        row = await cur.fetchone()
        if not row:
            await cb.answer("Сначала /start", show_alert=True)
            return
        uid = row["id"]
        cur = await db.execute(
            "SELECT r.id,r.status,r.created_at,r.activated_at,"
            "u.telegram_id,u.username,u.full_name "
            "FROM referrals r JOIN users u ON u.id=r.referred_id "
            "WHERE r.referrer_id=? ORDER BY r.id DESC LIMIT 50",
            (uid,),
        )
        rows = await cur.fetchall()
    if not rows:
        await cb.message.answer("👥 Пока никто не перешёл по вашей ссылке.")
        await cb.answer()
        return
    lines, kb_rows = [], []
    for r in rows:
        who = (
            f"@{r['username']}"
            if r["username"]
            else (r["full_name"] or f"ID {r['telegram_id']}")
        )
        status = "🟢 активирован" if r["status"] == "activated" else "⚪ зарегистрирован"
        lines.append(f"👤 <b>{who}</b> · <code>{r['telegram_id']}</code> · {status}")
        kb_rows.append([
            InlineKeyboardButton(
                text=f"Написать {who}",
                url=f"tg://user?id={r['telegram_id']}",
            )
        ])
    text = "👥 <b>Ваши клиенты по реферальной ссылке</b>\n\n" + "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@router.message(Command("help"))
async def help_cmd(message: Message):
    await message.answer(
        "Команды:\n"
        "/start — открыть BeautySlot\n"
        "/id — показать ID\n"
        "/ref — реферальная ссылка\n"
        "/plans — тарифы\n"
        "/paysupport — помощь по оплате"
    )


@router.message(Command("paysupport"))
async def paysupport(message: Message):
    await message.answer(
        "🆘 По вопросам оплаты напишите в службу поддержки BeautySlot через раздел «Поддержка» в приложении. "
        "Укажите дату платежа и проблему. Не отправляйте данные банковских карт."
    )


@router.message(Command("plans"))
async def plans(message: Message):
    async with db_connection() as db:
        prices = await get_prices(db)
    if not prices:
        await message.answer("Тарифы временно недоступны.")
        return
    rows = [
        [InlineKeyboardButton(text=f"{m} мес. — {a} ⭐", callback_data=f"buy:{m}")]
        for m, a in sorted(prices.items(), key=lambda x: int(x[0]))
    ]
    await message.answer(
        "💎 <b>Выберите подписку BeautySlot</b>\nОплата — Telegram Stars.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
    )


@router.callback_query(F.data.startswith("buy:"))
async def buy(callback: CallbackQuery):
    try:
        months = int(callback.data.split(":")[1])
        async with db_connection() as db:
            prices = await get_prices(db)
        amount = int(prices[str(months)])
        await callback.message.answer_invoice(
            title=f"BeautySlot — {months} мес.",
            description=f"Подписка BeautySlot на {months} месяцев",
            payload=f"beautyslot:{callback.from_user.id}:{months}",
            currency="XTR",
            prices=[LabeledPrice(label=f"Подписка на {months} месяцев", amount=amount)],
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
                "SELECT id,referred_by,referral_rewarded FROM users WHERE telegram_id=?",
                (message.from_user.id,),
            )
            user = await cur.fetchone()
            if not user:
                await message.answer("Платёж получен, но профиль не найден. Обратитесь в поддержку.")
                return
            cur = await db.execute(
                "INSERT OR IGNORE INTO payments(owner_id,telegram_charge_id,amount,currency,months) VALUES(?,?,?,?,?)",
                (user["id"], payment.telegram_payment_charge_id, payment.total_amount, payment.currency, months),
            )
            inserted = cur.rowcount > 0
            await db.commit()
        if inserted:
            await extend_subscription(user["id"], months)
            if user["referred_by"] and not user["referral_rewarded"] and settings.referral_bonus_days:
                async with db_connection() as db:
                    await db.execute(
                        "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
                        "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
                        "ELSE datetime('now', ?) END WHERE id=?",
                        (f"+{settings.referral_bonus_days} days", f"+{settings.referral_bonus_days} days", user["referred_by"]),
                    )
                    await db.execute(
                        "UPDATE users SET referral_rewarded=1 WHERE id=? AND referral_rewarded=0",
                        (user["id"],),
                    )
                    await db.commit()
                await extend_subscription(user["id"], settings.referral_bonus_days)
            await message.answer("✅ Оплата прошла успешно! Подписка активирована.")
        else:
            await message.answer("Этот платёж уже был обработан.")
    except Exception:
        log.exception("Successful payment processing failed telegram_id=%s", message.from_user.id)
        await message.answer("Платёж получен. Если подписка не активировалась, обратитесь в /paysupport.")


# ================= АДМИН-ПАНЕЛЬ =================

class AdminFSM(StatesGroup):
    ticket_reply = State()
    promo_code = State()
    promo_months = State()
    promo_days = State()
    promo_max_uses = State()
    gift_days = State()
    prices = State()
    broadcast_text = State()


@router.message(Command("admin"))
async def admin_cmd(message: Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer("🛠 <b>Админ-панель BeautySlot</b>", reply_markup=admin_menu_kb())


def admin_menu_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📨 Обращения в поддержку", callback_data="adm:tickets")],
        [
            InlineKeyboardButton(text="🎟 Промокоды", callback_data="adm:promos"),
            InlineKeyboardButton(text="➕ Новый промокод", callback_data="adm:promo_new"),
        ],
        [InlineKeyboardButton(text="👥 Пользователи и подписки", callback_data="adm:users")],
        [InlineKeyboardButton(text="💰 Тарифы и цены", callback_data="adm:prices")],
        [InlineKeyboardButton(text="📢 Рассылка всем", callback_data="adm:broadcast")],
    ])


@router.callback_query(F.data == "adm:menu")
async def adm_menu(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    text = "🛠 <b>Админ-панель BeautySlot</b>"
    try:
        await cb.message.edit_text(text, reply_markup=admin_menu_kb())
    except Exception:
        await cb.message.answer(text, reply_markup=admin_menu_kb())
    await cb.answer()


@router.callback_query(F.data == "adm:tickets")
async def adm_tickets(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    async with db_connection() as db:
        cur = await db.execute(
            "SELECT t.id,t.status,t.created_at,t.message,u.telegram_id,u.username,u.full_name "
            "FROM tickets t JOIN users u ON u.id=t.owner_id ORDER BY t.id DESC LIMIT 15"
        )
        rows = await cur.fetchall()
    if not rows:
        await cb.message.answer("📨 Обращений нет.")
        await cb.answer()
        return
    lines, kb_rows = [], []
    for r in rows:
        who = f"@{r['username']}" if r["username"] else (r["full_name"] or str(r["telegram_id"]))
        status = "🟢" if r["status"] == "open" else "✅"
        short = (r["message"] or "").replace("\n", " ")[:55]
        lines.append(f"{status} <b>#{r['id']}</b> {who}: {short}…")
        kb_rows.append([
            InlineKeyboardButton(text=f"✉️ Ответить #{r['id']}", callback_data=f"adm:treply:{r['id']}"),
            InlineKeyboardButton(text="🗑", callback_data=f"adm:tdel:{r['id']}"),
        ])
    text = "📨 <b>Последние обращения</b>\n\n" + "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:tdel:"))
async def adm_tdel(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    tid = int(cb.data.split(":")[2])
    async with db_connection() as db:
        await db.execute("DELETE FROM tickets WHERE id=?", (tid,))
        await db.commit()
    await cb.answer("Удалено")
    await adm_tickets(cb)


@router.callback_query(F.data.startswith("adm:treply:"))
async def adm_treply(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    await state.set_state(AdminFSM.ticket_reply)
    await state.update_data(ticket_id=int(cb.data.split(":")[2]))
    await cb.message.answer("✍️ Введите ответ пользователю:")
    await cb.answer()


@router.message(AdminFSM.ticket_reply)
async def adm_treply_send(message: Message, state: FSMContext, bot: Bot):
    data = await state.get_data()
    tid = data.get("ticket_id")
    async with db_connection() as db:
        cur = await db.execute(
            "SELECT u.telegram_id FROM tickets t JOIN users u ON u.id=t.owner_id WHERE t.id=?",
            (tid,),
        )
        row = await cur.fetchone()
        if not row:
            await message.answer("Обращение не найдено.")
            await state.clear()
            return
        try:
            await bot.send_message(
                row["telegram_id"], "✉️ <b>Ответ службы поддержки BeautySlot:</b>\n\n" + message.text
            )
        except Exception:
            log.exception("Support reply failed ticket_id=%s", tid)
            await message.answer("❌ Не удалось доставить ответ пользователю.")
            await state.clear()
            return
        await db.execute(
            "UPDATE tickets SET status='answered', reply=?, replied_at=CURRENT_TIMESTAMP WHERE id=?",
            (message.text, tid),
        )
        await db.commit()
    await message.answer(f"✅ Ответ на обращение #{tid} отправлен.")
    await state.clear()


@router.callback_query(F.data == "adm:promos")
async def adm_promos(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    async with db_connection() as db:
        cur = await db.execute("SELECT * FROM promo_codes ORDER BY id DESC LIMIT 30")
        rows = await cur.fetchall()
    if not rows:
        await cb.message.answer("🎟 Промокодов пока нет. Создайте через «➕ Новый промокод».")
        await cb.answer()
        return
    lines, kb_rows = [], []
    for r in rows:
        benefit = f"+{r['months']} мес." if r["months"] else f"+{r['bonus_days']} дн."
        state_txt = "✅" if r["active"] else "❌"
        lines.append(f"{state_txt} <b>{r['code']}</b> · {benefit} · {r['uses']}/{r['max_uses']}")
        kb_rows.append([
            InlineKeyboardButton(text=f"🗑 Удалить {r['code']}", callback_data=f"adm:promdel:{r['id']}"),
        ])
    text = "🎟 <b>Промокоды</b>\n\n" + "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:promdel:"))
async def adm_promdel(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    pid = int(cb.data.split(":")[2])
    async with db_connection() as db:
        await db.execute("DELETE FROM promo_redemptions WHERE promo_id=?", (pid,))
        await db.execute("DELETE FROM promo_codes WHERE id=?", (pid,))
        await db.commit()
    await cb.answer("Промокод удалён")
    await adm_promos(cb)


@router.callback_query(F.data == "adm:promo_new")
async def adm_promo_new(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    await state.set_state(AdminFSM.promo_code)
    await cb.message.answer("🎟 Введите код промокода (латиница/цифры, 3–40 символов):")
    await cb.answer()


@router.message(AdminFSM.promo_code)
async def adm_promo_code(message: Message, state: FSMContext):
    code = (message.text or "").strip().upper()
    if not 3 <= len(code) <= 40:
        await message.answer("Код должен быть от 3 до 40 символов. Попробуйте ещё раз:")
        return
    await state.update_data(code=code)
    await state.set_state(AdminFSM.promo_months)
    await message.answer("Сколько <b>месяцев</b> подписки даёт промокод? (0, если только бонусные дни)")


@router.message(AdminFSM.promo_months)
async def adm_promo_months(message: Message, state: FSMContext):
    if not (message.text or "").isdigit():
        await message.answer("Введите число:")
        return
    await state.update_data(months=int(message.text))
    await state.set_state(AdminFSM.promo_days)
    await message.answer("Сколько <b>бонусных дней</b>? (0, если не нужны)")


@router.message(AdminFSM.promo_days)
async def adm_promo_days(message: Message, state: FSMContext):
    if not (message.text or "").isdigit():
        await message.answer("Введите число:")
        return
    data = await state.get_data()
    days = int(message.text)
    if data["months"] == 0 and days == 0:
        await message.answer("Нужно указать месяцы или дни — иначе промокод ни на что не действует. Введите бонусные дни:")
        return
    await state.update_data(days=days)
    await state.set_state(AdminFSM.promo_max_uses)
    await message.answer("Лимит использований (минимум 1):")


@router.message(AdminFSM.promo_max_uses)
async def adm_promo_max(message: Message, state: FSMContext):
    if not (message.text or "").isdigit() or int(message.text) < 1:
        await message.answer("Введите число не меньше 1:")
        return
    data = await state.get_data()
    async with db_connection() as db:
        try:
            await db.execute(
                "INSERT INTO promo_codes(code,months,bonus_days,max_uses) VALUES(?,?,?,?)",
                (data["code"], data["months"], data["days"], int(message.text)),
            )
            await db.commit()
        except Exception:
            await message.answer("❌ Такой код уже существует. Придумайте другой: /admin → Новый промокод.")
            await state.clear()
            return
    benefit = f"+{data['months']} мес." if data["months"] else f"+{data['days']} дн."
    await message.answer(f"✅ Промокод <b>{data['code']}</b> создан ({benefit}, лимит: {message.text}).")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📢 Отправить промокод всем пользователям", callback_data=f"adm:promosend:{data['code']}")],
        [InlineKeyboardButton(text="❌ Не отправлять", callback_data="adm:menu")],
    ])
    await message.answer("Отправить промокод пользователям бота?", reply_markup=kb)
    await state.clear()


@router.callback_query(F.data.startswith("adm:promosend:"))
async def adm_promo_send(cb: CallbackQuery, bot: Bot):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    code = cb.data.split(":", 2)[2]
    async with db_connection() as db:
        cur = await db.execute("SELECT telegram_id FROM users WHERE is_blocked=0")
        ids = [r["telegram_id"] for r in await cur.fetchall()]
    await cb.answer("Рассылка запущена…")
    ok = fail = 0
    for uid in ids:
        try:
            await bot.send_message(
                uid,
                f"🎁 <b>Вам промокод от BeautySlot!</b>\n\nВведите код <b>{code}</b> в разделе «Профиль и подписка» мини-приложения, чтобы активировать бонус.",
            )
            ok += 1
        except Exception:
            fail += 1
    await cb.message.answer(f"📢 Рассылка промокода <b>{code}</b> завершена:\n✅ доставлено: {ok}\n❌ не доставлено: {fail}")


@router.callback_query(F.data == "adm:users")
async def adm_users(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    async with db_connection() as db:
        cur = await db.execute(
            "SELECT id,telegram_id,username,full_name,subscription_until FROM users ORDER BY id DESC LIMIT 20"
        )
        rows = await cur.fetchall()
    if not rows:
        await cb.message.answer("👥 Пользователей нет.")
        await cb.answer()
        return
    lines, kb_rows = [], []
    for r in rows:
        who = f"@{r['username']}" if r["username"] else (r["full_name"] or "—")
        sub = (r["subscription_until"] or "—")[:10]
        lines.append(f"<b>#{r['id']}</b> {who} · <code>{r['telegram_id']}</code> · до {sub}")
        kb_rows.append([InlineKeyboardButton(text=f"🎁 Продлить #{r['id']}", callback_data=f"adm:gift:{r['id']}")])
        kb_rows.append([InlineKeyboardButton(text=f"🗑 Сбросить подписку #{r['id']}", callback_data=f"adm:clearsub:{r['id']}")])
    text = "👥 <b>Последние пользователи</b>\n\n" + "\n".join(lines)
    kb = InlineKeyboardMarkup(inline_keyboard=kb_rows)
    try:
        await cb.message.edit_text(text, reply_markup=kb)
    except Exception:
        await cb.message.answer(text, reply_markup=kb)
    await cb.answer()


@router.callback_query(F.data.startswith("adm:clearsub:"))
async def adm_clearsub(cb: CallbackQuery):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    target = int(cb.data.split(":")[2])
    async with db_connection() as db:
        await db.execute("UPDATE users SET subscription_until=NULL WHERE id=?", (target,))
        await db.commit()
    await cb.answer("Подписка сброшена")
    await adm_users(cb)


@router.callback_query(F.data.startswith("adm:gift:"))
async def adm_gift(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    await state.update_data(target_id=int(cb.data.split(":")[2]))
    await state.set_state(AdminFSM.gift_days)
    await cb.message.answer("🎁 На сколько дней продлить подписку? (1–3650)")
    await cb.answer()


@router.message(AdminFSM.gift_days)
async def adm_gift_days(message: Message, state: FSMContext, bot: Bot):
    if not (message.text or "").isdigit() or not 1 <= int(message.text) <= 3650:
        await message.answer("Введите число от 1 до 3650:")
        return
    days = int(message.text)
    target = (await state.get_data())["target_id"]
    async with db_connection() as db:
        cur = await db.execute(
            "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
            "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
            "ELSE datetime('now', ?) END WHERE id=?",
            (f"+{days} days", f"+{days} days", target),
        )
        await db.commit()
        if not cur.rowcount:
            await message.answer("❌ Пользователь не найден.")
            await state.clear()
            return
        cur = await db.execute("SELECT telegram_id FROM users WHERE id=?", (target,))
        tg_id = (await cur.fetchone())["telegram_id"]
    try:
        await bot.send_message(
            tg_id,
            f"🎁 Вам продлили подписку на {days} дн. администратором BeautySlot.",
        )
    except Exception:
        log.exception("Gift notify failed user_id=%s", target)
    await message.answer(f"✅ Подписка пользователя #{target} продлена на {days} дн.")
    await state.clear()


@router.callback_query(F.data == "adm:prices")
async def adm_prices(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    async with db_connection() as db:
        prices = await get_prices(db)
    text = "\n".join(f"• {m} мес. — {p} ⭐" for m, p in sorted(prices.items(), key=lambda x: int(x[0])))
    await state.set_state(AdminFSM.prices)
    await cb.message.answer(
        f"💰 <b>Текущие тарифы:</b>\n{text}\n\n"
        "Введите новые цены в формате <code>месяцы:цена</code> через запятую, например:\n"
        "<code>1:100, 3:270, 6:500, 12:900</code>"
    )
    await cb.answer()


@router.message(AdminFSM.prices)
async def adm_prices_set(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    try:
        if raw.startswith("{"):
            data = json.loads(raw)
            prices = {str(int(k)): int(v) for k, v in data.items()}
        else:
            prices = {}
            for part in raw.split(","):
                k, v = part.split(":")
                prices[str(int(k.strip()))] = int(v.strip())
        if not prices or any(v <= 0 for v in prices.values()):
            raise ValueError
    except Exception:
        await message.answer("❌ Формат: <code>1:100, 3:270</code> или JSON.")
        return
    async with db_connection() as db:
        await db.execute(
            "INSERT INTO settings(key,value) VALUES('prices_json',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (json.dumps(prices),),
        )
        await db.commit()
    await message.answer("✅ Тарифы обновлены.")
    await state.clear()


@router.callback_query(F.data == "adm:broadcast")
async def adm_broadcast(cb: CallbackQuery, state: FSMContext):
    if not is_admin(cb.from_user.id):
        await cb.answer("Нет доступа", show_alert=True)
        return
    await state.set_state(AdminFSM.broadcast_text)
    await cb.message.answer("📢 Введите текст рассылки — отправлю всем пользователям бота:")
    await cb.answer()


@router.message(AdminFSM.broadcast_text)
async def adm_broadcast_send(message: Message, state: FSMContext, bot: Bot):
    async with db_connection() as db:
        cur = await db.execute("SELECT telegram_id FROM users WHERE is_blocked=0")
        ids = [r["telegram_id"] for r in await cur.fetchall()]
    ok = fail = 0
    for uid in ids:
        try:
            await bot.send_message(uid, message.text)
            ok += 1
        except Exception:
            fail += 1
    await message.answer(f"📢 Рассылка завершена:\n✅ доставлено: {ok}\n❌ не доставлено: {fail}")
    await state.clear()
