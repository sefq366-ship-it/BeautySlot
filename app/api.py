from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Header, Query, Request
from pydantic import BaseModel, Field
from app.auth import extract_user_id, is_admin_user, require_admin
from app.config import settings
from app.db import get_db
from app.services import (
    apply_promo_code,
    build_messenger_links,
    ensure_user_profile,
    run_backup_and_send_to_main_admin,
)

router = APIRouter(prefix="/api")


class ClientIn(BaseModel):
    full_name: str = Field(..., min_length=1)
    phone: str = Field(..., min_length=5)
    telegram_id: Optional[int] = None
    telegram_username: str = ""
    master_id: Optional[int] = None
    procedure_id: Optional[int] = None
    appointment_date: str = ""
    appointment_time: str = ""
    promo_code_used: str = ""
    discount_percent: int = 0
    notes: str = ""
    status: str = "new"


class ProcedureIn(BaseModel):
    title: str = Field(..., min_length=1)
    category: str = "Основные услуги"
    duration_min: int = 60
    price: float = 0
    description: str = ""
    is_active: int = 1


class MasterIn(BaseModel):
    name: str = Field(..., min_length=1)
    specialty: str = ""
    phone: str = ""
    work_schedule: str = "Пн-Сб 10:00–20:00"
    is_active: int = 1


class SupportIn(BaseModel):
    telegram_id: Optional[int] = None
    sender_name: str = Field(..., min_length=1)
    contact: str = ""
    message: str = Field(..., min_length=2)


class PromoCheckIn(BaseModel):
    promo_code: str
    telegram_id: Optional[int] = None
    phone: str = ""


async def notify_admin_bot(request: Request, text: str) -> None:
    bot = getattr(request.app.state, "bot", None)
    main_admin_id = settings.primary_admin_id
    if bot and main_admin_id:
        try:
            await bot.send_message(chat_id=main_admin_id, text=text, parse_mode="HTML")
        except Exception as e:
            print(f"[NOTIFY ADMIN ERROR] {e}")


@router.get("/health")
async def health_check():
    return {"status": "ok", "service": "BEAUTYSLOT"}


@router.get("/me")
async def get_current_context(
    x_telegram_init_data: Optional[str] = Header(default=None, alias="X-Telegram-Init-Data"),
    x_admin_id: Optional[str] = Header(default=None, alias="X-Admin-Id"),
    admin_id: Optional[int] = Query(default=None),
    user_id: Optional[int] = Query(default=None),
):
    resolved_uid = extract_user_id(x_telegram_init_data, x_admin_id, admin_id) or user_id
    admin_flag = is_admin_user(resolved_uid)
    profile = None
    if resolved_uid:
        profile = await ensure_user_profile(resolved_uid)
    return {
        "user_id": resolved_uid,
        "is_admin": admin_flag,
        "profile": profile,
        "referral_rules": {
            "inviter_discount": settings.REFERRAL_INVITER_DISCOUNT,
            "invitee_discount": settings.REFERRAL_INVITEE_DISCOUNT,
        },
    }


@router.get("/public/bootstrap")
async def get_public_bootstrap():
    db = await get_db()
    try:
        m_cur = await db.execute("SELECT * FROM masters WHERE is_active = 1 ORDER BY id ASC")
        masters = [dict(r) for r in await m_cur.fetchall()]

        p_cur = await db.execute("SELECT * FROM procedures WHERE is_active = 1 ORDER BY category ASC, title ASC")
        procedures = [dict(r) for r in await p_cur.fetchall()]

        return {
            "masters": masters,
            "procedures": procedures,
            "referral_rules": {
                "inviter_discount": settings.REFERRAL_INVITER_DISCOUNT,
                "invitee_discount": settings.REFERRAL_INVITEE_DISCOUNT,
            },
        }
    finally:
        await db.close()


@router.post("/public/promo/validate")
async def validate_promo(payload: PromoCheckIn):
    code = payload.promo_code.strip().upper()
    if not code:
        raise HTTPException(status_code=400, detail="Введите промокод")
    db = await get_db()
    try:
        cur = await db.execute("SELECT telegram_id, full_name, referral_code FROM users WHERE UPPER(referral_code) = ?", (code,))
        inviter = await cur.fetchone()
        if not inviter:
            return {"valid": False, "message": "Промокод не найден."}
        if payload.telegram_id and int(inviter["telegram_id"]) == int(payload.telegram_id):
            return {"valid": False, "message": "Нельзя применить свой собственный промокод."}
        return {
            "valid": True,
            "promo_code": inviter["referral_code"],
            "discount_percent": settings.REFERRAL_INVITEE_DISCOUNT,
            "message": f"Промокод активен! Скидка {settings.REFERRAL_INVITEE_DISCOUNT}% будет применена.",
        }
    finally:
        await db.close()


@router.post("/public/register")
async def register_client_booking(payload: ClientIn, request: Request):
    db = await get_db()
    try:
        applied_discount = payload.discount_percent or 0
        promo_msg = ""
        if payload.promo_code_used.strip():
            promo_res = await apply_promo_code(
                payload.promo_code_used,
                invitee_telegram_id=payload.telegram_id,
                invitee_phone=payload.phone,
            )
            if promo_res.get("valid"):
                applied_discount = max(applied_discount, int(promo_res.get("invitee_discount", 0)))
                promo_msg = f"\n🎁 Промокод: <b>{payload.promo_code_used.strip().upper()}</b> (скидка {applied_discount}%)"

        if payload.telegram_id:
            await ensure_user_profile(payload.telegram_id, payload.telegram_username, payload.full_name)
            await db.execute(
                "UPDATE users SET phone = COALESCE(NULLIF(?, ''), phone), full_name = COALESCE(NULLIF(?, ''), full_name) WHERE telegram_id = ?",
                (payload.phone, payload.full_name, payload.telegram_id),
            )

        cur = await db.execute(
            """
            INSERT INTO clients (
                telegram_id, full_name, phone, telegram_username,
                master_id, procedure_id, appointment_date, appointment_time,
                promo_code_used, discount_percent, notes, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.telegram_id,
                payload.full_name.strip(),
                payload.phone.strip(),
                payload.telegram_username.strip().lstrip("@"),
                payload.master_id,
                payload.procedure_id,
                payload.appointment_date.strip(),
                payload.appointment_time.strip(),
                payload.promo_code_used.strip().upper(),
                applied_discount,
                payload.notes.strip(),
                payload.status or "new",
            ),
        )
        client_id = cur.lastrowid
        await db.commit()

        master_name = "Не выбран"
        if payload.master_id:
            mc = await db.execute("SELECT name FROM masters WHERE id = ?", (payload.master_id,))
            mr = await mc.fetchone()
            if mr:
                master_name = mr["name"]

        proc_name = "Не выбрана"
        if payload.procedure_id:
            pc = await db.execute("SELECT title, price FROM procedures WHERE id = ?", (payload.procedure_id,))
            pr = await pc.fetchone()
            if pr:
                proc_name = f"{pr['title']} ({pr['price']} ₽)"

        links = build_messenger_links(payload.phone, payload.telegram_username, payload.full_name)
        admin_text = (
            f"🆕 <b>Новая заявка / регистрация клиента #{client_id}</b>\n"
            f"👤 Клиент: <b>{payload.full_name}</b>\n"
            f"📞 Телефон: <code>{links['phone_normalized'] or payload.phone}</code>\n"
            f"💇‍♀️ Мастер: <b>{master_name}</b>\n"
            f"💅 Услуга: <b>{proc_name}</b>\n"
            f"📅 Дата/время: {payload.appointment_date or '—'} {payload.appointment_time or ''}"
            f"{promo_msg}\n"
            f"📝 Комментарий: {payload.notes or '—'}"
        )
        await notify_admin_bot(request, admin_text)

        return {
            "status": "ok",
            "id": client_id,
            "discount_percent": applied_discount,
            "message": "Данные успешно отправлены и сохранены! Администратор уже получил уведомление.",
        }
    finally:
        await db.close()


@router.post("/public/support")
async def submit_support_ticket(payload: SupportIn, request: Request):
    db = await get_db()
    try:
        cur = await db.execute(
            "INSERT INTO support_tickets (telegram_id, sender_name, contact, message) VALUES (?, ?, ?, ?)",
            (
                payload.telegram_id,
                payload.sender_name.strip(),
                payload.contact.strip(),
                payload.message.strip(),
            ),
        )
        ticket_id = cur.lastrowid
        await db.commit()

        admin_text = (
            f"🆘 <b>Новое обращение в поддержку #{ticket_id}</b>\n"
            f"👤 От: <b>{payload.sender_name}</b>\n"
            f"📱 Контакт / TG ID: <code>{payload.contact or payload.telegram_id or 'не указан'}</code>\n"
            f"💬 Сообщение:\n{payload.message}"
        )
        await notify_admin_bot(request, admin_text)
        return {"status": "ok", "ticket_id": ticket_id, "message": "Обращение отправлено администратору!"}
    finally:
        await db.close()


@router.get("/admin/dashboard")
async def get_admin_dashboard(admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        c_cur = await db.execute(
            """
            SELECT c.*,
                   m.name AS master_name,
                   p.title AS procedure_title,
                   p.price AS procedure_price
            FROM clients c
            LEFT JOIN masters m ON c.master_id = m.id
            LEFT JOIN procedures p ON c.procedure_id = p.id
            ORDER BY c.id DESC
            """
        )
        clients = []
        for row in await c_cur.fetchall():
            item = dict(row)
            item["messenger_links"] = build_messenger_links(
                item.get("phone", ""),
                item.get("telegram_username", ""),
                item.get("full_name", ""),
            )
            clients.append(item)

        m_cur = await db.execute("SELECT * FROM masters ORDER BY id ASC")
        masters = [dict(r) for r in await m_cur.fetchall()]

        p_cur = await db.execute("SELECT * FROM procedures ORDER BY category ASC, id DESC")
        procedures = [dict(r) for r in await p_cur.fetchall()]

        s_cur = await db.execute("SELECT * FROM support_tickets ORDER BY id DESC LIMIT 50")
        tickets = [dict(r) for r in await s_cur.fetchall()]

        r_cur = await db.execute(
            """
            SELECT r.*, u.full_name AS inviter_name, u.username AS inviter_username
            FROM referral_usages r
            LEFT JOIN users u ON r.inviter_telegram_id = u.telegram_id
            ORDER BY r.id DESC LIMIT 50
            """
        )
        referrals = [dict(r) for r in await r_cur.fetchall()]

        return {
            "admin_id": admin_uid,
            "clients": clients,
            "masters": masters,
            "procedures": procedures,
            "tickets": tickets,
            "referrals": referrals,
        }
    finally:
        await db.close()


@router.post("/admin/clients")
async def admin_create_client(payload: ClientIn, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        applied_discount = payload.discount_percent or 0
        if payload.promo_code_used.strip():
            promo_res = await apply_promo_code(
                payload.promo_code_used,
                invitee_telegram_id=payload.telegram_id,
                invitee_phone=payload.phone,
            )
            if promo_res.get("valid"):
                applied_discount = max(applied_discount, int(promo_res.get("invitee_discount", 0)))

        cur = await db.execute(
            """
            INSERT INTO clients (
                telegram_id, full_name, phone, telegram_username,
                master_id, procedure_id, appointment_date, appointment_time,
                promo_code_used, discount_percent, notes, status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.telegram_id,
                payload.full_name.strip(),
                payload.phone.strip(),
                payload.telegram_username.strip().lstrip("@"),
                payload.master_id,
                payload.procedure_id,
                payload.appointment_date.strip(),
                payload.appointment_time.strip(),
                payload.promo_code_used.strip().upper(),
                applied_discount,
                payload.notes.strip(),
                payload.status or "confirmed",
            ),
        )
        await db.commit()
        return {"status": "ok", "id": cur.lastrowid}
    finally:
        await db.close()


@router.put("/admin/clients/{client_id}")
async def admin_update_client(client_id: int, payload: ClientIn, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        cur = await db.execute("SELECT id FROM clients WHERE id = ?", (client_id,))
        if not await cur.fetchone():
            raise HTTPException(status_code=404, detail="Клиент не найден")

        await db.execute(
            """
            UPDATE clients
            SET full_name = ?,
                phone = ?,
                telegram_username = ?,
                master_id = ?,
                procedure_id = ?,
                appointment_date = ?,
                appointment_time = ?,
                promo_code_used = ?,
                discount_percent = ?,
                notes = ?,
                status = ?,
                updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                payload.full_name.strip(),
                payload.phone.strip(),
                payload.telegram_username.strip().lstrip("@"),
                payload.master_id,
                payload.procedure_id,
                payload.appointment_date.strip(),
                payload.appointment_time.strip(),
                payload.promo_code_used.strip().upper(),
                payload.discount_percent,
                payload.notes.strip(),
                payload.status or "confirmed",
                client_id,
            ),
        )
        await db.commit()
        return {"status": "ok"}
    finally:
        await db.close()


@router.delete("/admin/clients/{client_id}")
async def admin_delete_client(client_id: int, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        await db.execute("DELETE FROM clients WHERE id = ?", (client_id,))
        await db.commit()
        return {"status": "ok"}
    finally:
        await db.close()


@router.post("/admin/procedures")
async def admin_create_procedure(payload: ProcedureIn, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        cur = await db.execute(
            "INSERT INTO procedures (title, category, duration_min, price, description, is_active) VALUES (?, ?, ?, ?, ?, ?)",
            (
                payload.title.strip(),
                payload.category.strip() or "Основные услуги",
                payload.duration_min,
                payload.price,
                payload.description.strip(),
                payload.is_active,
            ),
        )
        await db.commit()
        return {"status": "ok", "id": cur.lastrowid}
    finally:
        await db.close()


@router.put("/admin/procedures/{proc_id}")
async def admin_update_procedure(proc_id: int, payload: ProcedureIn, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        cur = await db.execute("SELECT id FROM procedures WHERE id = ?", (proc_id,))
        if not await cur.fetchone():
            raise HTTPException(status_code=404, detail="Процедура не найдена")

        await db.execute(
            "UPDATE procedures SET title = ?, category = ?, duration_min = ?, price = ?, description = ?, is_active = ? WHERE id = ?",
            (
                payload.title.strip(),
                payload.category.strip() or "Основные услуги",
                payload.duration_min,
                payload.price,
                payload.description.strip(),
                payload.is_active,
                proc_id,
            ),
        )
        await db.commit()
        return {"status": "ok"}
    finally:
        await db.close()


@router.delete("/admin/procedures/{proc_id}")
async def admin_delete_procedure(proc_id: int, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        await db.execute("DELETE FROM procedures WHERE id = ?", (proc_id,))
        await db.commit()
        return {"status": "ok"}
    finally:
        await db.close()


@router.post("/admin/masters")
async def admin_create_master(payload: MasterIn, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        cur = await db.execute(
            "INSERT INTO masters (name, specialty, phone, work_schedule, is_active) VALUES (?, ?, ?, ?, ?)",
            (
                payload.name.strip(),
                payload.specialty.strip(),
                payload.phone.strip(),
                payload.work_schedule.strip(),
                payload.is_active,
            ),
        )
        await db.commit()
        return {"status": "ok", "id": cur.lastrowid}
    finally:
        await db.close()


@router.put("/admin/masters/{master_id}")
async def admin_update_master(master_id: int, payload: MasterIn, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        await db.execute(
            "UPDATE masters SET name = ?, specialty = ?, phone = ?, work_schedule = ?, is_active = ? WHERE id = ?",
            (
                payload.name.strip(),
                payload.specialty.strip(),
                payload.phone.strip(),
                payload.work_schedule.strip(),
                payload.is_active,
                master_id,
            ),
        )
        await db.commit()
        return {"status": "ok"}
    finally:
        await db.close()


@router.delete("/admin/masters/{master_id}")
async def admin_delete_master(master_id: int, admin_uid: int = Depends(require_admin)):
    db = await get_db()
    try:
        await db.execute("DELETE FROM masters WHERE id = ?", (master_id,))
        await db.commit()
        return {"status": "ok"}
    finally:
        await db.close()


@router.post("/admin/backup")
async def admin_trigger_backup(request: Request, admin_uid: int = Depends(require_admin)):
    bot = getattr(request.app.state, "bot", None)
    path = await run_backup_and_send_to_main_admin(bot, reason=f"Ручной бэкап (админ {admin_uid})")
    return {"status": "ok", "backup_path": path, "message": "Бэкап создан и отправлен главному админу в бот."}
