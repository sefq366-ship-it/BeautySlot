from contextlib import asynccontextmanager
import json
import logging
import os
from datetime import datetime, timezone, timedelta
from fastapi import FastAPI, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import httpx
from app.auth import current_user, active_user
from app.config import settings
from app.db import connect
from app.services import get_prices

@asynccontextmanager
async def db_connection():
    db = await connect()
    try:
        yield db
    finally:
        await db.close()

log = logging.getLogger("beautyslot.api")

DEFAULT_CATEGORIES = [
    "Ногтевой сервис",
    "Волосы и парикмахерские услуги",
    "Брови и ресницы",
    "Макияж",
    "Косметология и уход за кожей",
    "Массаж и SPA",
    "Депиляция",
    "Перманентный макияж",
    "Тату и пирсинг",
    "Свадебные и выездные услуги",
    "Другое",
]

class ClientIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=40)
    notes: str = Field(default="", max_length=2000)

class ServiceIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    category: str = Field(default="Другое", max_length=100)
    price: int = Field(default=0, ge=0, le=10000000)
    duration: int = Field(default=60, ge=5, le=1440)

class AppointmentIn(BaseModel):
    client_id: int
    service_id: int | None = None
    starts_at: str
    ends_at: str
    notes: str = ""
    reminder: dict | None = None

class TicketIn(BaseModel):
    message: str = Field(min_length=3, max_length=4000)

class BetaIn(BaseModel):
    payload: dict

class MaterialIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    unit: str = Field(default="шт.", max_length=20)
    quantity: float = Field(default=0, ge=0)
    price_per_unit: int = Field(default=0, ge=0)

def build_api(bot):
    app = FastAPI(title="BeautySlot API", version="1.0.0")

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("Unhandled API error path=%s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Внутренняя ошибка сервера"})

    @app.get("/health")
    async def health():
        async with db_connection() as db:
            await db.execute("SELECT 1")
        return {"status": "ok", "service": "beautyslot"}

    @app.get("/api/me")
    async def me(user=Depends(current_user)):
        async with db_connection() as db:
            cur = await db.execute("SELECT COUNT(*) n FROM clients WHERE owner_id=?", (user["id"],))
            clients = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM appointments WHERE owner_id=? AND date(starts_at)=date('now','localtime') AND status='booked'",
                (user["id"],),
            )
            today = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM services WHERE owner_id=? AND active=1", (user["id"],)
            )
            services = (await cur.fetchone())["n"]
        return {
            "id": user["id"],
            "telegram_id": user["telegram_id"],
            "name": user["full_name"],
            "username": user["username"],
            "subscription_until": user["subscription_until"],
            "clients": clients,
            "today_appointments": today,
            "services": services,
            "is_admin": user["telegram_id"] in settings.admin_ids,
        }

    @app.get("/api/profile")
    async def get_profile(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute("SELECT * FROM master_profiles WHERE user_id=?", (user["id"],))
            row = await cur.fetchone()
        if not row:
            return {
                "display_name": user["full_name"],
                "studio_name": "",
                "specialization": "",
                "city": "",
                "phone": "",
                "photo_url": "",
                "description": "",
                "address": "",
                "channels": {"telegram": False, "max": False, "whatsapp": False, "sms": False},
            }
        data = dict(row)
        data["channels"] = json.loads(data.pop("channels_json") or "{}")
        return data

    @app.put("/api/profile")
    async def save_profile(payload: dict, user=Depends(active_user)):
        allowed = {
            "display_name": 120,
            "studio_name": 120,
            "specialization": 120,
            "city": 100,
            "phone": 40,
            "photo_url": 500,
            "description": 2000,
            "address": 300,
        }
        values = {k: str(payload.get(k, "")).strip()[:limit] for k, limit in allowed.items()}
        if not values["display_name"]:
            raise HTTPException(400, "Укажите имя мастера")
        channels = payload.get("channels") or {}
        channels = {k: bool(channels.get(k)) for k in ("telegram", "max", "whatsapp", "sms")}
        async with db_connection() as db:
            await db.execute(
                "INSERT INTO master_profiles(user_id,display_name,studio_name,specialization,city,phone,photo_url,description,address,channels_json) "
                "VALUES(?,?,?,?,?,?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET "
                "display_name=excluded.display_name,studio_name=excluded.studio_name,"
                "specialization=excluded.specialization,city=excluded.city,phone=excluded.phone,"
                "photo_url=excluded.photo_url,description=excluded.description,"
                "address=excluded.address,channels_json=excluded.channels_json",
                (
                    user["id"],
                    values["display_name"],
                    values["studio_name"],
                    values["specialization"],
                    values["city"],
                    values["phone"],
                    values["photo_url"],
                    values["description"],
                    values["address"],
                    json.dumps(channels),
                ),
            )
            await db.execute(
                "UPDATE users SET full_name=? WHERE id=?", (values["display_name"], user["id"])
            )
            await db.commit()
        return {"ok": True}

    @app.put("/api/clients/{client_id}/contacts")
    async def save_client_contacts(client_id: int, payload: dict, user=Depends(active_user)):
        channels = payload.get("contacts") or {}
        allowed = {"telegram", "max", "whatsapp", "sms"}
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"])
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            for channel, value in channels.items():
                if channel not in allowed:
                    continue
                value = str(value or "").strip()[:300]
                await db.execute(
                    "DELETE FROM client_contacts WHERE client_id=? AND channel=?",
                    (client_id, channel),
                )
                if value:
                    await db.execute(
                        "INSERT INTO client_contacts(client_id,channel,value) VALUES(?,?,?)",
                        (client_id, channel, value),
                    )
            await db.commit()
        return {"ok": True}

    @app.get("/api/clients/{client_id}/contacts")
    async def get_client_contacts(client_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"])
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            cur = await db.execute(
                "SELECT channel,value FROM client_contacts WHERE client_id=?", (client_id,)
            )
            return {r["channel"]: r["value"] for r in await cur.fetchall()}

    @app.get("/api/referral")
    async def referral(user=Depends(current_user)):
        return {
            "referral_link": f"https://t.me/{settings.bot_username}?start=ref_{user['id']}",
            "bonus_days": settings.referral_bonus_days,
        }

    @app.get("/api/categories")
    async def categories(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT title FROM categories WHERE owner_id IS NULL OR owner_id=? ORDER BY is_default DESC,title",
                (user["id"],),
            )
            custom = [r["title"] for r in await cur.fetchall()]
        return list(dict.fromkeys(DEFAULT_CATEGORIES + custom))

    @app.post("/api/categories")
    async def add_category(payload: dict, user=Depends(active_user)):
        title = str(payload.get("title", "")).strip()[:100]
        if len(title) < 2:
            raise HTTPException(400, "Название слишком короткое")
        async with db_connection() as db:
            await db.execute("INSERT INTO categories(owner_id,title) VALUES(?,?)", (user["id"], title))
            await db.commit()
        return {"ok": True}

    @app.get("/api/clients")
    async def clients(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id,name,phone,notes,telegram_id,username,max_id,whatsapp,sms_phone,created_at "
                "FROM clients WHERE owner_id=? ORDER BY name",
                (user["id"],),
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/clients")
    async def create_client(payload: ClientIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO clients(owner_id,name,phone,notes) VALUES(?,?,?,?)",
                (user["id"], payload.name.strip(), payload.phone.strip(), payload.notes.strip()),
            )
            await db.commit()
            return {"id": cur.lastrowid, "ok": True}

    @app.put("/api/clients/{client_id}")
    async def update_client(client_id: int, payload: ClientIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE clients SET name=?,phone=?,notes=? WHERE id=? AND owner_id=?",
                (
                    payload.name.strip(),
                    payload.phone.strip(),
                    payload.notes.strip(),
                    client_id,
                    user["id"],
                ),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Клиент не найден")
        return {"ok": True}

    @app.delete("/api/clients/{client_id}")
    async def delete_client(client_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"])
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            cur = await db.execute(
                "SELECT id FROM appointments WHERE client_id=? AND owner_id=? LIMIT 1",
                (client_id, user["id"]),
            )
            if await cur.fetchone():
                raise HTTPException(
                    409,
                    "Нельзя удалить клиента с историей записей. Сначала отмените или сохраните историю.",
                )
            await db.execute("DELETE FROM client_contacts WHERE client_id=?", (client_id,))
            await db.execute(
                "DELETE FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"])
            )
            await db.commit()
        return {"ok": True}

    @app.get("/api/services")
    async def services(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id,title,category,price,duration FROM services WHERE owner_id=? AND active=1 ORDER BY title",
                (user["id"],),
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/services")
    async def create_service(payload: ServiceIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO services(owner_id,title,category,price,duration) VALUES(?,?,?,?,?)",
                (user["id"], payload.title.strip(), payload.category, payload.price, payload.duration),
            )
            await db.commit()
            return {"id": cur.lastrowid, "ok": True}

    @app.put("/api/services/{service_id}")
    async def update_service(service_id: int, payload: ServiceIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE services SET title=?,category=?,price=?,duration=? WHERE id=? AND owner_id=?",
                (
                    payload.title.strip(),
                    payload.category,
                    payload.price,
                    payload.duration,
                    service_id,
                    user["id"],
                ),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Услуга не найдена")
        return {"ok": True}

    @app.delete("/api/services/{service_id}")
    async def delete_service(service_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE services SET active=0 WHERE id=? AND owner_id=?",
                (service_id, user["id"]),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Услуга не найдена")
        return {"ok": True}

    @app.get("/api/appointments")
    async def appointments(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT a.id,a.client_id,c.name client_name,a.service_id,s.title service_title,"
                "a.starts_at,a.ends_at,a.status,a.notes FROM appointments a "
                "JOIN clients c ON c.id=a.client_id "
                "LEFT JOIN services s ON s.id=a.service_id "
                "WHERE a.owner_id=? ORDER BY a.starts_at DESC LIMIT 300",
                (user["id"],),
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/appointments")
    async def create_appointment(payload: AppointmentIn, user=Depends(active_user)):
        try:
            raw_start = payload.starts_at.replace("Z", "+00:00")
            raw_end = payload.ends_at.replace("Z", "+00:00")
            start = datetime.fromisoformat(raw_start)
            end = datetime.fromisoformat(raw_end)
        except ValueError:
            raise HTTPException(400, "Используйте ISO дату/время")
        if end <= start:
            raise HTTPException(400, "Окончание должно быть позже начала")

        start_utc = start.astimezone(timezone.utc).replace(tzinfo=None)
        end_utc = end.astimezone(timezone.utc).replace(tzinfo=None)

        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM clients WHERE id=? AND owner_id=?",
                (payload.client_id, user["id"]),
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            if payload.service_id:
                cur = await db.execute(
                    "SELECT id FROM services WHERE id=? AND owner_id=?",
                    (payload.service_id, user["id"]),
                )
                if not await cur.fetchone():
                    raise HTTPException(404, "Услуга не найдена")
            cur = await db.execute(
                "SELECT id FROM appointments WHERE owner_id=? AND status='booked' AND starts_at < ? AND ends_at > ?",
                (user["id"], payload.ends_at, payload.starts_at),
            )
            if await cur.fetchone():
                raise HTTPException(409, "Это время пересекается с другой записью")
            cur = await db.execute(
                "INSERT INTO appointments(owner_id,client_id,service_id,starts_at,ends_at,notes) "
                "VALUES(?,?,?,?,?,?)",
                (
                    user["id"],
                    payload.client_id,
                    payload.service_id,
                    payload.starts_at,
                    payload.ends_at,
                    payload.notes,
                ),
            )
            appointment_id = cur.lastrowid
            reminder = getattr(payload, "reminder", None)
            if isinstance(reminder, dict) and reminder.get("enabled"):
                minutes = int(reminder.get("minutes_before", 60))
                if minutes < 5 or minutes > 10080:
                    raise HTTPException(400, "Напоминание должно быть от 5 минут до 7 дней")
                channel = str(reminder.get("channel", "telegram"))
                if channel not in {"telegram", "max", "whatsapp", "sms"}:
                    raise HTTPException(400, "Неизвестный канал")
                cur = await db.execute(
                    "SELECT * FROM master_profiles WHERE user_id=?", (user["id"],)
                )
                profile = await cur.fetchone()
                if not profile:
                    raise HTTPException(
                        400, "Сначала заполните анкету мастера и настройте каналы связи"
                    )
                enabled = json.loads(profile["channels_json"] or "{}")
                if not enabled.get(channel):
                    raise HTTPException(400, "Выбранный канал не включён в анкете мастера")
                cur = await db.execute(
                    "SELECT name,phone,username,max_id,whatsapp,sms_phone FROM clients WHERE id=? AND owner_id=?",
                    (payload.client_id, user["id"]),
                )
                client = await cur.fetchone()
                cur = (
                    await db.execute(
                        "SELECT title FROM services WHERE id=? AND owner_id=?",
                        (payload.service_id, user["id"]),
                    )
                    if payload.service_id
                    else None
                )
                service = await cur.fetchone() if cur else None
                when_local = (start_utc + timedelta(hours=settings.tz_offset)).strftime("%d.%m.%Y в %H:%M")
                text_message = (
                    f"Здравствуйте, {client['name']}! Напоминаю о записи: "
                    f"{service['title'] if service else 'услуга'} — {when_local}. "
                    f"Мастер: {profile['display_name']}. "
                    f"Адрес: {profile['address'] or profile['city']}."
                )
                remind_at = (start_utc - timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M:%S")
                await db.execute(
                    "INSERT INTO reminders(owner_id,appointment_id,remind_at,channel,message) "
                    "VALUES(?,?,?,?,?) "
                    "ON CONFLICT(appointment_id,channel) DO UPDATE SET "
                    "remind_at=excluded.remind_at, message=excluded.message, status='pending', error=NULL",
                    (user["id"], appointment_id, remind_at, channel, text_message),
                )
            await db.commit()
            return {"id": appointment_id, "ok": True}

    @app.patch("/api/appointments/{appointment_id}/cancel")
    async def cancel_appointment(appointment_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT status FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Запись не найдена")
            if row["status"] != "booked":
                raise HTTPException(400, "Эту запись уже нельзя отменить")
            await db.execute(
                "UPDATE appointments SET status='cancelled' WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            await db.execute(
                "UPDATE reminders SET status='cancelled' WHERE appointment_id=? AND owner_id=? AND status='pending'",
                (appointment_id, user["id"]),
            )
            await db.commit()
        return {"ok": True}

    @app.put("/api/appointments/{appointment_id}")
    async def update_appointment(
        appointment_id: int, payload: AppointmentIn, user=Depends(active_user)
    ):
        try:
            raw_start = payload.starts_at.replace("Z", "+00:00")
            raw_end = payload.ends_at.replace("Z", "+00:00")
            start = datetime.fromisoformat(raw_start)
            end = datetime.fromisoformat(raw_end)
        except ValueError:
            raise HTTPException(400, "Используйте ISO дату/время")
        if end <= start:
            raise HTTPException(400, "Окончание должно быть позже начала")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT status FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Запись не найдена")
            if row["status"] != "booked":
                raise HTTPException(400, "Эту запись уже нельзя редактировать")
            cur = await db.execute(
                "SELECT id FROM appointments WHERE owner_id=? AND status='booked' AND id!=? "
                "AND starts_at < ? AND ends_at > ?",
                (user["id"], appointment_id, payload.ends_at, payload.starts_at),
            )
            if await cur.fetchone():
                raise HTTPException(409, "Это время пересекается с другой записью")
            await db.execute(
                "UPDATE appointments SET client_id=?,service_id=?,starts_at=?,ends_at=?,notes=? "
                "WHERE id=? AND owner_id=?",
                (
                    payload.client_id,
                    payload.service_id,
                    payload.starts_at,
                    payload.ends_at,
                    payload.notes,
                    appointment_id,
                    user["id"],
                ),
            )
            await db.commit()
        return {"ok": True}

    @app.post("/api/tickets")
    async def ticket(payload: TicketIn, user=Depends(active_user)):
        async with db_connection() as db:
            await db.execute(
                "INSERT INTO tickets(owner_id,message) VALUES(?,?)",
                (user["id"], payload.message),
            )
            await db.commit()
            cur = await db.execute(
                "SELECT telegram_id,username,full_name FROM users WHERE id=?", (user["id"],)
            )
            urow = await cur.fetchone()
        if bot and urow:
            who = (
                ("@" + urow["username"])
                if urow["username"]
                else (urow["full_name"] or f"ID {urow['telegram_id']}")
            )
            for admin_id in settings.admin_ids:
                try:
                    await bot.send_message(
                        admin_id,
                        f"📨 <b>Новое обращение в поддержку</b>\n"
                        f"👤 От: {who} (TG ID <code>{urow['telegram_id']}</code>)\n\n"
                        f"{payload.message[:900]}",
                    )
                except Exception:
                    log.exception("Admin ticket notify failed admin_id=%s", admin_id)
        return {"ok": True}

    @app.get("/api/tickets")
    async def my_tickets(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id,message,reply,replied_at,status,created_at "
                "FROM tickets WHERE owner_id=? ORDER BY id DESC LIMIT 50",
                (user["id"],),
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/beta-feedback")
    async def beta(payload: BetaIn, user=Depends(active_user)):
        async with db_connection() as db:
            await db.execute(
                "INSERT INTO beta_feedback(owner_id,payload) VALUES(?,?)",
                (user["id"], json.dumps(payload.payload, ensure_ascii=False)),
            )
            await db.commit()
        return {"ok": True}

    @app.get("/api/admin/beta-feedback")
    async def admin_beta_feedback(limit: int = 100, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        limit = max(1, min(limit, 500))
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT b.id,b.payload,b.created_at,u.telegram_id,u.username,u.full_name "
                "FROM beta_feedback b JOIN users u ON u.id=b.owner_id "
                "ORDER BY b.id DESC LIMIT ?",
                (limit,),
            )
            rows = await cur.fetchall()
        return [
            {
                "id": r["id"],
                "payload": json.loads(r["payload"]),
                "created_at": r["created_at"],
                "telegram_id": r["telegram_id"],
                "username": r["username"],
                "full_name": r["full_name"],
            }
            for r in rows
        ]

    @app.get("/api/admin/overview")
    async def admin_overview(user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            result = {}
            for table in (
                "users",
                "clients",
                "services",
                "appointments",
                "payments",
                "tickets",
                "beta_feedback",
            ):
                cur = await db.execute(f"SELECT COUNT(*) n FROM {table}")
                result[table] = (await cur.fetchone())["n"]
        return result

    @app.post("/api/redeem")
    async def redeem_promo(payload: dict, user=Depends(current_user)):
        code = str(payload.get("code", "")).strip().upper()
        if not code:
            raise HTTPException(400, "Введите промокод")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT * FROM promo_codes WHERE code=? AND active=1", (code,)
            )
            promo = await cur.fetchone()
            if not promo or promo["uses"] >= promo["max_uses"]:
                raise HTTPException(404, "Промокод недействителен или лимит исчерпан")
            try:
                await db.execute(
                    "INSERT INTO promo_redemptions(promo_id,user_id) VALUES(?,?)",
                    (promo["id"], user["id"]),
                )
            except Exception:
                raise HTTPException(409, "Вы уже использовали этот промокод")
            await db.execute(
                "UPDATE promo_codes SET uses=uses+1 WHERE id=?", (promo["id"],)
            )
            if promo["months"]:
                await db.execute(
                    "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
                    "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
                    "ELSE datetime('now', ?) END WHERE id=?",
                    (
                        f"+{promo['months']} months",
                        f"+{promo['months']} months",
                        user["id"],
                    ),
                )
            elif promo["bonus_days"]:
                await db.execute(
                    "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
                    "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
                    "ELSE datetime('now', ?) END WHERE id=?",
                    (
                        f"+{promo['bonus_days']} days",
                        f"+{promo['bonus_days']} days",
                        user["id"],
                    ),
                )
            await db.commit()
        return {"ok": True, "message": "Промокод активирован"}

    @app.get("/api/admin/promocodes")
    async def list_promos(user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            cur = await db.execute("SELECT * FROM promo_codes ORDER BY id DESC LIMIT 200")
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/admin/promocodes")
    async def create_promo(payload: dict, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        code = str(payload.get("code", "")).strip().upper()
        months = int(payload.get("months", 0))
        days = int(payload.get("bonus_days", 0))
        max_uses = int(payload.get("max_uses", 1))
        if (
            len(code) < 3
            or len(code) > 40
            or months < 0
            or days < 0
            or (months == 0 and days == 0)
            or max_uses < 1
        ):
            raise HTTPException(400, "Некорректные параметры промокода")
        async with db_connection() as db:
            try:
                await db.execute(
                    "INSERT INTO promo_codes(code,months,bonus_days,max_uses) VALUES(?,?,?,?)",
                    (code, months, days, max_uses),
                )
                await db.commit()
            except Exception:
                raise HTTPException(409, "Такой промокод уже существует")
        return {"ok": True}

    @app.delete("/api/admin/promocodes/{promo_id}")
    async def delete_promo(promo_id: int, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            await db.execute("DELETE FROM promo_redemptions WHERE promo_id=?", (promo_id,))
            cur = await db.execute("DELETE FROM promo_codes WHERE id=?", (promo_id,))
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Промокод не найден")
        return {"ok": True}

    @app.post("/api/admin/users/{target_id}/gift")
    async def gift_subscription(target_id: int, payload: dict, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        days = int(payload.get("days", 0))
        if days < 1 or days > 3650:
            raise HTTPException(400, "Количество дней должно быть от 1 до 3650")
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
                "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
                "ELSE datetime('now', ?) END WHERE id=?",
                (f"+{days} days", f"+{days} days", target_id),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Пользователь не найден")
        return {"ok": True}

    @app.delete("/api/admin/users/{target_id}/subscription")
    async def clear_subscription(target_id: int, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE users SET subscription_until=NULL WHERE id=?", (target_id,)
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Пользователь не найден")
        return {"ok": True}

    @app.get("/api/admin/tickets")
    async def admin_tickets(user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT t.id,t.owner_id,u.telegram_id,u.username,u.full_name,t.message,t.reply,t.status,t.created_at "
                "FROM tickets t JOIN users u ON u.id=t.owner_id ORDER BY t.id DESC LIMIT 300"
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.delete("/api/admin/tickets/{ticket_id}")
    async def delete_ticket(ticket_id: int, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            cur = await db.execute("DELETE FROM tickets WHERE id=?", (ticket_id,))
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Обращение не найдено")
        return {"ok": True}

    @app.post("/api/admin/tickets/{ticket_id}/reply")
    async def reply_ticket(ticket_id: int, payload: dict, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        message = str(payload.get("message", "")).strip()[:3500]
        if len(message) < 2:
            raise HTTPException(400, "Введите ответ")
        if bot is None:
            raise HTTPException(503, "Telegram-бот не настроен")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT t.id,u.telegram_id FROM tickets t JOIN users u ON u.id=t.owner_id WHERE t.id=?",
                (ticket_id,),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Обращение не найдено")
            try:
                await bot.send_message(
                    row["telegram_id"], "Ответ службы поддержки BeautySlot:\n\n" + message
                )
            except Exception:
                log.exception("Support reply failed ticket_id=%s", ticket_id)
                raise HTTPException(
                    502, "Не удалось доставить ответ пользователю через Telegram"
                )
            await db.execute(
                "UPDATE tickets SET status='answered', reply=?, replied_at=CURRENT_TIMESTAMP WHERE id=?",
                (message, ticket_id),
            )
            await db.commit()
        return {"ok": True}

    @app.get("/api/admin/users")
    async def admin_users(user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id,telegram_id,username,full_name,created_at,subscription_until,is_blocked "
                "FROM users ORDER BY id DESC LIMIT 500"
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.get("/api/admin/prices")
    async def admin_prices_get(user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        async with db_connection() as db:
            return await get_prices(db)

    @app.put("/api/admin/prices")
    async def admin_prices_put(payload: dict, user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        try:
            prices = {str(int(k)): int(v) for k, v in payload.items() if int(v) > 0}
        except Exception:
            raise HTTPException(400, "Некорректные тарифы")
        if not prices:
            raise HTTPException(400, "Некорректные тарифы")
        async with db_connection() as db:
            await db.execute(
                "INSERT INTO settings(key,value) VALUES('prices_json',?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (json.dumps(prices),),
            )
            await db.commit()
        return {"ok": True, "prices": prices}

    @app.get("/api/admin/backups")
    async def list_backups(user=Depends(current_user)):
        if user["telegram_id"] not in settings.admin_ids:
            raise HTTPException(403, "Доступ запрещён")
        if not os.path.isdir(settings.backup_dir):
            return {"files": []}
        files = sorted(
            (f for f in os.listdir(settings.backup_dir) if f.endswith(".db.enc")),
            reverse=True,
        )
        return {"files": files[:50]}

    @app.get("/api/prices")
    async def public_prices(user=Depends(current_user)):
        async with db_connection() as db:
            prices = await get_prices(db)
        return {
            "prices": prices,
            "bot_username": settings.bot_username,
        }

    @app.get("/api/materials")
    async def materials(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT * FROM materials WHERE owner_id=? ORDER BY name", (user["id"],)
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/materials")
    async def create_material(payload: MaterialIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO materials(owner_id,name,unit,quantity,price_per_unit) VALUES(?,?,?,?,?)",
                (
                    user["id"],
                    payload.name.strip(),
                    payload.unit.strip() or "шт.",
                    payload.quantity,
                    payload.price_per_unit,
                ),
            )
            await db.commit()
            return {"id": cur.lastrowid, "ok": True}

    @app.put("/api/materials/{material_id}")
    async def update_material(
        material_id: int, payload: MaterialIn, user=Depends(active_user)
    ):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE materials SET name=?,unit=?,quantity=?,price_per_unit=? WHERE id=? AND owner_id=?",
                (
                    payload.name.strip(),
                    payload.unit.strip() or "шт.",
                    payload.quantity,
                    payload.price_per_unit,
                    material_id,
                    user["id"],
                ),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Расходник не найден")
        return {"ok": True}

    @app.delete("/api/materials/{material_id}")
    async def delete_material(material_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "DELETE FROM materials WHERE id=? AND owner_id=?", (material_id, user["id"])
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Расходник не найден")
        return {"ok": True}

    @app.post("/api/materials/{material_id}/use")
    async def use_material(material_id: int, payload: dict, user=Depends(active_user)):
        qty = float(payload.get("quantity", 0))
        if qty <= 0:
            raise HTTPException(400, "Количество должно быть больше 0")
        appointment_id = payload.get("appointment_id")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT quantity FROM materials WHERE id=? AND owner_id=?",
                (material_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Расходник не найден")
            if row["quantity"] < qty:
                raise HTTPException(409, f"На складе осталось {row['quantity']}")
            await db.execute(
                "UPDATE materials SET quantity=quantity-? WHERE id=?", (qty, material_id)
            )
            await db.execute(
                "INSERT INTO material_usage(owner_id,material_id,appointment_id,quantity) VALUES(?,?,?,?)",
                (user["id"], material_id, appointment_id, qty),
            )
            await db.commit()
        return {"ok": True}

    @app.get("/api/analytics")
    async def analytics(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT COUNT(*) n FROM appointments WHERE owner_id=? AND status='booked' "
                "AND starts_at>=datetime('now','-30 days')",
                (user["id"],),
            )
            appointments_count = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM clients WHERE owner_id=?", (user["id"],)
            )
            clients_count = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM services WHERE owner_id=? AND active=1", (user["id"],)
            )
            services_count = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COALESCE(SUM(s.price),0) total FROM appointments a "
                "LEFT JOIN services s ON s.id=a.service_id "
                "WHERE a.owner_id=? AND a.status='booked' AND a.starts_at>=datetime('now','-30 days')",
                (user["id"],),
            )
            revenue_estimate = (await cur.fetchone())["total"]
        return {
            "period_days": 30,
            "appointments": appointments_count,
            "clients": clients_count,
            "active_services": services_count,
            "estimated_revenue": revenue_estimate,
            "note": "Оценка по стоимости услуг в активных записях, не является бухгалтерской выручкой.",
        }

    @app.post("/api/ai-analysis")
    async def ai_analysis(user=Depends(active_user)):
        if not settings.groq_api_key:
            raise HTTPException(
                503, "ИИ-аналитика не настроена: добавьте GROQ_API_KEY в Environment"
            )
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT COUNT(*) n FROM appointments WHERE owner_id=? AND status='booked' "
                "AND starts_at>=datetime('now','-30 days')",
                (user["id"],),
            )
            appt = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM clients WHERE owner_id=?", (user["id"],)
            )
            clients_total = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COALESCE(SUM(s.price),0) total FROM appointments a "
                "LEFT JOIN services s ON s.id=a.service_id "
                "WHERE a.owner_id=? AND a.status='booked' AND a.starts_at>=datetime('now','-30 days')",
                (user["id"],),
            )
            revenue = (await cur.fetchone())["total"]
            cur = await db.execute(
                "SELECT s.title,COUNT(*) n FROM appointments a "
                "JOIN services s ON s.id=a.service_id "
                "WHERE a.owner_id=? AND a.status='booked' AND a.starts_at>=datetime('now','-30 days') "
                "GROUP BY s.id ORDER BY n DESC LIMIT 5",
                (user["id"],),
            )
            popular = [dict(r) for r in await cur.fetchall()]
        summary = {
            "period_days": 30,
            "appointments": appt,
            "clients": clients_total,
            "estimated_service_value": revenue,
            "popular_services": popular,
        }
        prompt = (
            "Проанализируй обезличенную статистику бьюти-мастера. Не выдумывай данные. "
            "Дай 3 коротких вывода и 2 практические рекомендации на русском. "
            "Если данных мало, прямо скажи. Статистика JSON: "
            + json.dumps(summary, ensure_ascii=False)
        )
        try:
            async with httpx.AsyncClient(timeout=35) as client:
                response = await client.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {settings.groq_api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": settings.groq_model,
                        "messages": [{"role": "user", "content": prompt}],
                        "temperature": 0.2,
                        "max_tokens": 250,
                    },
                )
                response.raise_for_status()
                result = response.json()["choices"][0]["message"]["content"]
            return {
                "model": settings.groq_model,
                "analysis": result,
                "source": "aggregated statistics only",
            }
        except Exception:
            log.exception("Groq analytics request failed user_id=%s", user["id"])
            raise HTTPException(
                502, "ИИ-анализ временно недоступен. Ошибка записана в лог."
            )

    return app
