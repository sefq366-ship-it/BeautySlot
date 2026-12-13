from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from app.auth import is_admin_user
from app.config import settings
from app.services import apply_promo_code, ensure_user_profile, run_backup_and_send_to_main_admin

router = Router()


class ReferralStates(StatesGroup):
    waiting_promo = State()


class SupportStates(StatesGroup):
    waiting_message = State()


def get_main_keyboard(user_id: int) -> ReplyKeyboardMarkup:
    base_url = settings.WEBAPP_URL.rstrip("/")
    rows = [
        [
            KeyboardButton(
                text="📱 Открыть приложение",
                web_app=WebAppInfo(url=f"{base_url}/"),
            )
        ],
        [
            KeyboardButton(text="🎁 Реферальный промокод"),
            KeyboardButton(text="🆘 Поддержка"),
        ],
    ]
    if is_admin_user(user_id):
        rows.append(
            [
                KeyboardButton(
                    text="🛠 Админ-панель",
                    web_app=WebAppInfo(url=f"{base_url}/?tab=admin&admin_id={user_id}"),
                ),
                KeyboardButton(text="🗄 Бэкап БД"),
            ]
        )
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def get_admin_inline_keyboard(user_id: int) -> InlineKeyboardMarkup:
    base_url = settings.WEBAPP_URL.rstrip("/")
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="🛠 Открыть Админ-панель Mini App",
                    web_app=WebAppInfo(url=f"{base_url}/?tab=admin&admin_id={user_id}"),
                )
            ],
            [
                InlineKeyboardButton(
                    text="📱 Открыть запись клиентов",
                    web_app=WebAppInfo(url=f"{base_url}/"),
                )
            ],
        ]
    )


async def configure_bot_commands(bot: Bot) -> None:
    await bot.set_my_commands([], scope=BotCommandScopeAllPrivateChats())
    admin_commands = [BotCommand(command="admin", description="Открыть админ-панель")]
    for admin_id in settings.admin_id_list:
        try:
            await bot.set_my_commands(admin_commands, scope=BotCommandScopeChat(chat_id=admin_id))
        except Exception:
            pass


@router.message(Command("admin"))
async def cmd_admin(message: Message, state: FSMContext) -> None:
    await state.clear()
    uid = message.from_user.id
    if not is_admin_user(uid):
        await message.answer(
            "⛔ У вас нет прав администратора. Используйте кнопки меню ниже.",
            reply_markup=get_main_keyboard(uid),
        )
        return

    await ensure_user_profile(uid, message.from_user.username or "", message.from_user.full_name or "")
    await message.answer(
        "🛠 <b>Панель управления BEAUTYSLOT</b>\n\n"
        "Нажмите кнопку ниже, чтобы открыть админ-панель в Mini App (клиенты, мастера, услуги, редактирование и связь в мессенджерах).",
        reply_markup=get_admin_inline_keyboard(uid),
        parse_mode="HTML",
    )
    await message.answer("Меню администратора активировано 👇", reply_markup=get_main_keyboard(uid))


@router.message(F.text == "🎁 Реферальный промокод")
async def btn_referral(message: Message, state: FSMContext) -> None:
    await state.clear()
    uid = message.from_user.id
    profile = await ensure_user_profile(uid, message.from_user.username or "", message.from_user.full_name or "")
    code = profile["referral_code"]
    inviter_disc = settings.REFERRAL_INVITER_DISCOUNT
    invitee_disc = settings.REFERRAL_INVITEE_DISCOUNT

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🎟 Ввести промокод друга", callback_data="enter_promo")],
        ]
    )
    await message.answer(
        f"🎁 <b>Реферальная программа с промокодами</b>\n\n"
        f"Ваш персональный промокод: <code>{code}</code>\n"
        f"• Новый клиент получает скидку <b>{invitee_disc}%</b> при записи по вашему коду.\n"
        f"• Вы получаете бонусную скидку <b>+{inviter_disc}%</b> за каждого приглашённого.\n\n"
        f"📊 Приглашено друзей: <b>{profile['referrals_count']}</b>\n"
        f"💰 Накопленная скидка: <b>{profile['discount_balance']}%</b>",
        reply_markup=kb,
        parse_mode="HTML",
    )


@router.callback_query(F.data == "enter_promo")
async def cb_enter_promo(callback, state: FSMContext) -> None:
    await state.set_state(ReferralStates.waiting_promo)
    await callback.message.answer("✍️ Отправьте промокод, который дал вам друг:")
    await callback.answer()


@router.message(ReferralStates.waiting_promo)
async def process_promo_input(message: Message, state: FSMContext) -> None:
    uid = message.from_user.id
    await ensure_user_profile(uid, message.from_user.username or "", message.from_user.full_name or "")
    res = await apply_promo_code(message.text or "", invitee_telegram_id=uid)
    await state.clear()
    await message.answer(res["message"], reply_markup=get_main_keyboard(uid))


@router.message(F.text == "🆘 Поддержка")
async def btn_support(message: Message, state: FSMContext) -> None:
    await state.set_state(SupportStates.waiting_message)
    await message.answer(
        "🆘 Напишите ваш вопрос или обращение одним сообщением — мы передадим его администратору:",
        reply_markup=get_main_keyboard(message.from_user.id),
    )


@router.message(SupportStates.waiting_message)
async def process_support_message(message: Message, state: FSMContext, bot: Bot) -> None:
    uid = message.from_user.id
    user_name = message.from_user.full_name or "Пользователь"
    username = f"@{message.from_user.username}" if message.from_user.username else f"ID {uid}"
    text = (message.text or "").strip()
    await state.clear()

    main_admin = settings.primary_admin_id
    if main_admin:
        try:
            await bot.send_message(
                chat_id=main_admin,
                text=(
                    f"🆘 <b>Обращение в поддержку из бота</b>\n"
                    f"👤 От: <b>{user_name}</b> ({username})\n"
                    f"💬 Текст:\n{text}"
                ),
                parse_mode="HTML",
            )
        except Exception as e:
            print(f"[BOT SUPPORT FORWARD ERROR] {e}")

    await message.answer("✅ Ваше обращение отправлено администратору!", reply_markup=get_main_keyboard(uid))


@router.message(F.text == "🗄 Бэкап БД")
async def btn_manual_backup(message: Message, bot: Bot) -> None:
    uid = message.from_user.id
    if not is_admin_user(uid):
        return
    await message.answer("⏳ Создаю резервную копию базы данных...")
    await run_backup_and_send_to_main_admin(bot, reason=f"Ручной запрос из бота (админ {uid})")


@router.message(~F.text.startswith("/"))
async def handle_any_text(message: Message) -> None:
    uid = message.from_user.id
    await ensure_user_profile(uid, message.from_user.username or "", message.from_user.full_name or "")
    await message.answer(
        "👋 Добро пожаловать в <b>BEAUTYSLOT</b>!\n"
        "Используйте кнопки меню ниже для записи, просмотра промокода или связи с поддержкой.",
        reply_markup=get_main_keyboard(uid),
        parse_mode="HTML",
    )


def create_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(router)
    return dp
