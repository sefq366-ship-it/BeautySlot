from contextlib import asynccontextmanager
import json
import logging
import os
import random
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
    min_quantity: float = Field(default=0, ge=0)

class TemplateIn(BaseModel):
    title: str = Field(default="", max_length=120)
    body: str = Field(min_length=1, max_length=4000)

async def audit(db, owner_id: int, action: str, entity: str, entity_id: int | None = None, details: str = ""):
    if not settings.audit_enabled:
        return
    try:
        await db.execute(
            "INSERT INTO audit_log(owner_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
            (owner_id, action, entity, entity_id, details[:500]),
        )
    except Exception:
        pass

async def _activate_referral_if_needed(db, user_id: int):
    """Если пользователь пришёл по реферальной ссылке и сделал первое полезное действие — активировать реферал и начислить награды."""
    cur = await db.execute("SELECT referred_by FROM users WHERE id=?", (user_id,))
    row = await cur.fetchone()
    if not row or not row["referred_by"]:
        return
    referrer_id = row["referred_by"]
    cur = await db.execute(
        "SELECT id,status FROM referrals WHERE referrer_id=? AND referred_id=?",
        (referrer_id, user_id),
    )
    ref = await cur.fetchone()
    if ref and ref["status"] == "activated":
        return
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    if ref:
        await db.execute(
            "UPDATE referrals SET status='activated', activated_at=? WHERE id=?",
            (now, ref["id"]),
        )
    else:
        cur = await db.execute(
            "INSERT INTO referrals(referrer_id,referred_id,status,activated_at) VALUES(?,?,?,?)",
            (referrer_id, user_id, "activated", now),
        )
        ref_id = cur.lastrowid
        ref = {"id": ref_id}
    # +1 спин за подтверждённого друга
    await db.execute(
        "INSERT INTO spin_credits(user_id,source_referral_id) VALUES(?,?)",
        (referrer_id, ref["id"]),
    )
    # Награды по лестнице
    cur = await db.execute(
        "SELECT COUNT(*) n FROM referrals WHERE referrer_id=? AND status='activated'",
        (referrer_id,),
    )
    activated_count = (await cur.fetchone())["n"]
    cur = await db.execute(
        "SELECT milestone FROM referral_rewards WHERE user_id=? AND kind='ladder'",
        (referrer_id,),
    )
    granted = {r["milestone"] for r in await cur.fetchall() if r["milestone"]}
    for step in settings.referral_ladder:
        friends = int(step.get("friends", 0))
        days = int(step.get("days", 0))
        if friends <= 0 or days <= 0:
            continue
        if activated_count >= friends and friends not in granted:
            await db.execute(
                "INSERT INTO referral_rewards(user_id,kind,milestone,days) VALUES(?,?,?,?)",
                (referrer_id, "ladder", friends, days),
            )
            await _extend_subscription_days(db, referrer_id, days)
    # Бонус приглашённому (двусторонняя выгода)
    bonus_for_referred = int(getattr(settings, "referral_bonus_days", 0) or 0)
    if bonus_for_referred > 0:
        await db.execute(
            "INSERT INTO referral_rewards(user_id,kind,milestone,days) VALUES(?,?,?,?)",
            (user_id, "welcome", 0, bonus_for_referred),
        )
        await _extend_subscription_days(db, user_id, bonus_for_referred)

async def _extend_subscription_days(db, user_id: int, days: int):
    if days <= 0:
        return
    await db.execute(
        "UPDATE users SET subscription_until=CASE "
        "WHEN subscription_until IS NOT NULL AND subscription_until>datetime('now') "
        "THEN datetime(subscription_until, ?) "
        "ELSE datetime('now', ?) END WHERE id=?",
        (f"+{days} days", f"+{days} days", user_id),
    )

def _weighted_choice(prizes):
    total = sum(max(0, int(p.get("weight", 0))) for p in prizes)
    if total <= 0:
        return None
    r = random.uniform(0, total)
    upto = 0
    for p in prizes:
        w = max(0, int(p.get("weight", 0)))
        upto += w
        if r <= upto:
            return p
    return prizes[-1]

def build_api(bot):
    app = FastAPI(title="BeautySlot API", version="1.2.0")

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
            cur = await db.execute(
                "SELECT COUNT(*) n FROM reminders WHERE owner_id=? AND status='pending'", (user["id"],)
            )
            pending_reminders = (await cur.fetchone())["n"]
            cur = await db.execute("SELECT * FROM master_profiles WHERE user_id=?", (user["id"],))
            prof = await cur.fetchone()
        return {
            "id": user["id"],
            "telegram_id": user["telegram_id"],
            "name": user["full_name"],
            "username": user["username"],
            "avatar_url": user.get("avatar_url") or "",
            "subscription_until": user["subscription_until"],
            "clients": clients,
            "today_appointments": today,
            "services": services,
            "pending_reminders": pending_reminders,
            "profile_saved": bool(prof["profile_saved"]) if prof else False,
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
                "tz_offset": settings.default_tz_offset,
                "work_hours": {},
                "default_reminder_channel": "telegram",
                "default_reminder_minutes": 60,
                "profile_saved": False,
            }
        data = dict(row)
        data["channels"] = json.loads(data.pop("channels_json") or "{}")
        data["work_hours"] = json.loads(data.pop("work_hours_json") or "{}")
        data["profile_saved"] = bool(data.get("profile_saved"))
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
        tz_offset = int(payload.get("tz_offset", settings.default_tz_offset) or settings.default_tz_offset)
        work_hours = payload.get("work_hours") or {}
        default_channel = str(payload.get("default_reminder_channel", "telegram"))
        if default_channel not in {"telegram", "max", "whatsapp", "sms"}:
            default_channel = "telegram"
        try:
            default_minutes = int(payload.get("default_reminder_minutes", 60))
        except Exception:
            default_minutes = 60
        if default_minutes < 5 or default_minutes > 10080:
            default_minutes = 60
        async with db_connection() as db:
            await db.execute(
                "INSERT INTO master_profiles("
                "user_id,display_name,studio_name,specialization,city,phone,photo_url,description,address,"
                "channels_json,tz_offset,work_hours_json,default_reminder_channel,default_reminder_minutes,profile_saved"
                ") VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,1) "
                "ON CONFLICT(user_id) DO UPDATE SET "
                "display_name=excluded.display_name,studio_name=excluded.studio_name,"
                "specialization=excluded.specialization,city=excluded.city,phone=excluded.phone,"
                "photo_url=excluded.photo_url,description=excluded.description,"
                "address=excluded.address,channels_json=excluded.channels_json,"
                "tz_offset=excluded.tz_offset,work_hours_json=excluded.work_hours_json,"
                "default_reminder_channel=excluded.default_reminder_channel,"
                "default_reminder_minutes=excluded.default_reminder_minutes,profile_saved=1",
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
                    tz_offset,
                    json.dumps(work_hours, ensure_ascii=False),
                    default_channel,
                    default_minutes,
                ),
            )
            await db.execute(
                "UPDATE users SET full_name=? WHERE id=?", (values["display_name"], user["id"])
            )
            await audit(db, user["id"], "update", "profile", user["id"])
            await db.commit()
        return {"ok": True, "profile_saved": True}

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
            await audit(db, user["id"], "update_contacts", "client", client_id)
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

    @app.patch("/api/clients/{client_id}/meta")
    async def update_client_meta(client_id: int, payload: dict, user=Depends(active_user)):
        tags = payload.get("tags")
        debt = payload.get("debt_amount")
        tg_hint_shown = payload.get("tg_hint_shown")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"])
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            if tags is not None:
                if isinstance(tags, list):
                    tags = ",".join(str(t).strip()[:40] for t in tags if str(t).strip())
                else:
                    tags = str(tags).strip()[:400]
                await db.execute("UPDATE clients SET tags=? WHERE id=?", (tags, client_id))
            if debt is not None:
                try:
                    debt_val = max(0, int(debt))
                except Exception:
                    raise HTTPException(400, "Некорректная сумма долга")
                await db.execute("UPDATE clients SET debt_amount=? WHERE id=?", (debt_val, client_id))
            if tg_hint_shown is not None:
                await db.execute(
                    "UPDATE clients SET tg_hint_shown=? WHERE id=?",
                    (1 if tg_hint_shown else 0, client_id),
                )
            await audit(db, user["id"], "update_meta", "client", client_id)
            await db.commit()
        return {"ok": True}

    @app.get("/api/clients/{client_id}/history")
    async def client_history(client_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"])
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            cur = await db.execute(
                "SELECT a.id,a.starts_at,a.ends_at,a.status,a.notes,a.paid_amount,s.title service_title "
                "FROM appointments a LEFT JOIN services s ON s.id=a.service_id "
                "WHERE a.client_id=? AND a.owner_id=? ORDER BY a.starts_at DESC LIMIT 100",
                (client_id, user["id"]),
            )
            visits = [dict(r) for r in await cur.fetchall()]
            cur = await db.execute(
                "SELECT COUNT(*) n, COALESCE(SUM(paid_amount),0) total FROM appointments "
                "WHERE client_id=? AND owner_id=? AND status='done'",
                (client_id, user["id"]),
            )
            row = await cur.fetchone()
            cur = await db.execute("SELECT debt_amount FROM clients WHERE id=?", (client_id,))
            debt = (await cur.fetchone())["debt_amount"] if cur else 0
        return {
            "visits": visits,
            "done_count": row["n"],
            "total_paid": row["total"],
            "debt_amount": debt or 0,
        }

    # ---------- Реферальная система ----------

    @app.get("/api/referral")
    async def referral(user=Depends(current_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT r.id,r.referred_id,r.status,r.created_at,r.activated_at,"
                "u.username,u.full_name,u.telegram_id,u.avatar_url "
                "FROM referrals r JOIN users u ON u.id=r.referred_id "
                "WHERE r.referrer_id=? ORDER BY r.id DESC LIMIT 200",
                (user["id"],),
            )
            refs = [dict(r) for r in await cur.fetchall()]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM referrals WHERE referrer_id=? AND status='activated'",
                (user["id"],),
            )
            activated = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT id,source_referral_id,used,created_at FROM spin_credits WHERE user_id=? ORDER BY id DESC LIMIT 100",
                (user["id"],),
            )
            credits = [dict(r) for r in await cur.fetchall()]
            cur = await db.execute(
                "SELECT id,prize,days,created_at FROM spin_history WHERE user_id=? ORDER BY id DESC LIMIT 50",
                (user["id"],),
            )
            spins = [dict(r) for r in await cur.fetchall()]
            cur = await db.execute(
                "SELECT milestone,days,created_at FROM referral_rewards WHERE user_id=? AND kind='ladder' ORDER BY milestone",
                (user["id"],),
            )
            ladder_awarded = [dict(r) for r in await cur.fetchall()]
            cur = await db.execute(
                "SELECT COUNT(*) n FROM spin_credits WHERE user_id=? AND used=0",
                (user["id"],),
            )
            available_spins = (await cur.fetchone())["n"]
        return {
            "referral_link": f"https://t.me/{settings.bot_username}?start=ref_{user['id']}",
            "bonus_days": settings.referral_bonus_days,
            "activated_count": activated,
            "ladder": settings.referral_ladder,
            "ladder_awarded": ladder_awarded,
            "referrals": refs,
            "spin_credits": credits,
            "available_spins": available_spins,
            "spin_prizes": settings.spin_prizes,
            "spin_history": spins,
        }

    @app.post("/api/referral/spin")
    async def referral_spin(user=Depends(current_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM spin_credits WHERE user_id=? AND used=0 ORDER BY id LIMIT 1",
                (user["id"],),
            )
            credit = await cur.fetchone()
            if not credit:
                raise HTTPException(400, "Нет доступных прокрутов")
            prize = _weighted_choice(settings.spin_prizes)
            if not prize:
                raise HTTPException(500, "Призы не настроены")
            await db.execute("UPDATE spin_credits SET used=1 WHERE id=?", (credit["id"],))
            days = int(prize.get("days", 0) or 0)
            await db.execute(
                "INSERT INTO spin_history(user_id,prize,days) VALUES(?,?,?)",
                (user["id"], prize.get("label", "Приз"), days),
            )
            if days > 0:
                await _extend_subscription_days(db, user["id"], days)
            await audit(db, user["id"], "spin", "referral", None, prize.get("label", ""))
            await db.commit()
        return {"ok": True, "prize": prize}

    # ---------- Шаблоны сообщений клиенту ----------

    @app.get("/api/templates")
    async def list_templates(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id,title,body,created_at FROM client_templates WHERE owner_id=? ORDER BY id DESC LIMIT 100",
                (user["id"],),
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/templates")
    async def create_template(payload: TemplateIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO client_templates(owner_id,title,body) VALUES(?,?,?)",
                (user["id"], payload.title.strip(), payload.body.strip()),
            )
            tid = cur.lastrowid
            await audit(db, user["id"], "create", "template", tid, payload.title)
            await db.commit()
        return {"id": tid, "ok": True}

    @app.put("/api/templates/{template_id}")
    async def update_template(template_id: int, payload: TemplateIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE client_templates SET title=?,body=? WHERE id=? AND owner_id=?",
                (payload.title.strip(), payload.body.strip(), template_id, user["id"]),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Шаблон не найден")
        return {"ok": True}

    @app.delete("/api/templates/{template_id}")
    async def delete_template(template_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "DELETE FROM client_templates WHERE id=? AND owner_id=?",
                (template_id, user["id"]),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Шаблон не найден")
        return {"ok": True}

    # ---------- Категории, клиенты, услуги ----------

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
            await audit(db, user["id"], "create", "category", None, title)
            await db.commit()
        return {"ok": True}

    @app.get("/api/clients")
    async def clients(q: str = "", user=Depends(active_user)):
        async with db_connection() as db:
            query = (
                "SELECT id,name,phone,notes,telegram_id,username,max_id,whatsapp,sms_phone,tags,debt_amount,tg_hint_shown,created_at "
                "FROM clients WHERE owner_id=?"
            )
            params = [user["id"]]
            if q.strip():
                like = f"%{q.strip()}%"
                query += " AND (name LIKE ? OR phone LIKE ? OR CAST(id AS TEXT) LIKE ? OR username LIKE ?)"
                params += [like, like, like, like]
            query += " ORDER BY name"
            cur = await db.execute(query, tuple(params))
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/clients")
    async def create_client(payload: ClientIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO clients(owner_id,name,phone,notes) VALUES(?,?,?,?)",
                (user["id"], payload.name.strip(), payload.phone.strip(), payload.notes.strip()),
            )
            cid = cur.lastrowid
            await audit(db, user["id"], "create", "client", cid, payload.name)
            await _activate_referral_if_needed(db, user["id"])
            await db.commit()
            return {"id": cid, "ok": True}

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
            await audit(db, user["id"], "update", "client", client_id)
            await db.commit()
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
            await audit(db, user["id"], "delete", "client", client_id)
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
            sid = cur.lastrowid
            await audit(db, user["id"], "create", "service", sid, payload.title)
            await _activate_referral_if_needed(db, user["id"])
            await db.commit()
            return {"id": sid, "ok": True}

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
            await audit(db, user["id"], "update", "service", service_id)
            await db.commit()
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
            await audit(db, user["id"], "delete", "service", service_id)
            await db.commit()
        return {"ok": True}

    # ---------- Записи ----------

    @app.get("/api/appointments")
    async def appointments(
        period: str = "",
        status: str = "",
        client_id: int | None = None,
        user=Depends(active_user),
    ):
        async with db_connection() as db:
            query = (
                "SELECT a.id,a.client_id,c.name client_name,a.service_id,s.title service_title,"
                "a.starts_at,a.ends_at,a.status,a.notes,a.paid_amount,a.paid_method "
                "FROM appointments a "
                "JOIN clients c ON c.id=a.client_id "
                "LEFT JOIN services s ON s.id=a.service_id "
                "WHERE a.owner_id=?"
            )
            params = [user["id"]]
            if status:
                query += " AND a.status=?"
                params.append(status)
            if client_id:
                query += " AND a.client_id=?"
                params.append(client_id)
            if period == "today":
                query += " AND date(a.starts_at)=date('now','localtime')"
            elif period == "week":
                query += " AND a.starts_at>=datetime('now','-7 days')"
            elif period == "month":
                query += " AND a.starts_at>=datetime('now','-30 days')"
            elif period == "past":
                query += " AND a.starts_at<datetime('now')"
            query += " ORDER BY a.starts_at DESC LIMIT 500"
            cur = await db.execute(query, tuple(params))
            return [dict(r) for r in await cur.fetchall()]

    async def _insert_reminder(db, user_id, appointment_id, start_utc, minutes, channel, client, service, profile, tz_offset):
        when_local = (start_utc + timedelta(hours=tz_offset)).strftime("%d.%m.%Y в %H:%M")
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
            (user_id, appointment_id, remind_at, channel, text_message),
        )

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
                tz_offset = int(profile["tz_offset"] or settings.default_tz_offset)
                await _insert_reminder(
                    db, user["id"], appointment_id, start_utc, minutes, channel,
                    client, service, profile, tz_offset
                )
            await audit(db, user["id"], "create", "appointment", appointment_id)
            await _activate_referral_if_needed(db, user["id"])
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
            await audit(db, user["id"], "cancel", "appointment", appointment_id)
            await db.commit()
        return {"ok": True}

    @app.patch("/api/appointments/{appointment_id}/done")
    async def done_appointment(appointment_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT status FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Запись не найдена")
            if row["status"] == "cancelled":
                raise HTTPException(400, "Отменённую запись нельзя завершить")
            await db.execute(
                "UPDATE appointments SET status='done' WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            await db.execute(
                "UPDATE reminders SET status='cancelled' WHERE appointment_id=? AND owner_id=? AND status='pending'",
                (appointment_id, user["id"]),
            )
            await audit(db, user["id"], "done", "appointment", appointment_id)
            await db.commit()
        return {"ok": True}

    @app.patch("/api/appointments/{appointment_id}/shift")
    async def shift_appointment(appointment_id: int, payload: dict, user=Depends(active_user)):
        try:
            minutes = int(payload.get("minutes", 0))
        except Exception:
            raise HTTPException(400, "Некорректный сдвиг")
        if minutes == 0:
            raise HTTPException(400, "Сдвиг не может быть 0")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT starts_at,ends_at,status FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Запись не найдена")
            if row["status"] != "booked":
                raise HTTPException(400, "Эту запись уже нельзя переносить")
            try:
                s = datetime.fromisoformat(row["starts_at"].replace("Z", "+00:00"))
                e = datetime.fromisoformat(row["ends_at"].replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(400, "Некорректные даты записи")
            s2 = s + timedelta(minutes=minutes)
            e2 = e + timedelta(minutes=minutes)
            new_s = s2.isoformat()
            new_e = e2.isoformat()
            cur = await db.execute(
                "SELECT id FROM appointments WHERE owner_id=? AND status='booked' AND id!=? "
                "AND starts_at < ? AND ends_at > ?",
                (user["id"], appointment_id, new_e, new_s),
            )
            if await cur.fetchone():
                raise HTTPException(409, "Это время пересекается с другой записью")
            await db.execute(
                "UPDATE appointments SET starts_at=?,ends_at=? WHERE id=? AND owner_id=?",
                (new_s, new_e, appointment_id, user["id"]),
            )
            await audit(db, user["id"], "shift", "appointment", appointment_id, f"{minutes} min")
            await db.commit()
        return {"ok": True, "starts_at": new_s, "ends_at": new_e}

    @app.post("/api/appointments/{appointment_id}/repeat")
    async def repeat_appointment(appointment_id: int, payload: dict, user=Depends(active_user)):
        try:
            weeks = int(payload.get("weeks", 4))
        except Exception:
            weeks = 4
        if weeks < 1 or weeks > 52:
            raise HTTPException(400, "Количество недель от 1 до 52")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT * FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Запись не найдена")
            try:
                s = datetime.fromisoformat(row["starts_at"].replace("Z", "+00:00"))
                e = datetime.fromisoformat(row["ends_at"].replace("Z", "+00:00"))
            except ValueError:
                raise HTTPException(400, "Некорректные даты записи")
            new_s = (s + timedelta(weeks=weeks)).isoformat()
            new_e = (e + timedelta(weeks=weeks)).isoformat()
            cur = await db.execute(
                "SELECT id FROM appointments WHERE owner_id=? AND status='booked' "
                "AND starts_at < ? AND ends_at > ?",
                (user["id"], new_e, new_s),
            )
            if await cur.fetchone():
                raise HTTPException(409, "Новое время пересекается с другой записью")
            cur = await db.execute(
                "INSERT INTO appointments(owner_id,client_id,service_id,starts_at,ends_at,notes) "
                "VALUES(?,?,?,?,?,?)",
                (
                    user["id"],
                    row["client_id"],
                    row["service_id"],
                    new_s,
                    new_e,
                    row["notes"] or "",
                ),
            )
            new_id = cur.lastrowid
            await audit(db, user["id"], "repeat", "appointment", new_id, f"from #{appointment_id} +{weeks}w")
            await db.commit()
        return {"id": new_id, "ok": True}

    @app.post("/api/appointments/{appointment_id}/pay")
    async def pay_appointment(appointment_id: int, payload: dict, user=Depends(active_user)):
        try:
            amount = int(payload.get("amount", 0))
        except Exception:
            raise HTTPException(400, "Некорректная сумма")
        if amount < 0:
            raise HTTPException(400, "Сумма не может быть отрицательной")
        method = str(payload.get("method", "")).strip()[:40] or "cash"
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT client_id FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            row = await cur.fetchone()
            if not row:
                raise HTTPException(404, "Запись не найдена")
            await db.execute(
                "UPDATE appointments SET paid_amount=paid_amount+?, paid_method=? WHERE id=? AND owner_id=?",
                (amount, method, appointment_id, user["id"]),
            )
            await db.execute(
                "INSERT INTO client_payments(owner_id,appointment_id,client_id,amount,method,note) "
                "VALUES(?,?,?,?,?,?)",
                (user["id"], appointment_id, row["client_id"], amount, method, str(payload.get("note", ""))[:300]),
            )
            await audit(db, user["id"], "pay", "appointment", appointment_id, f"{amount} {method}")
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
            await audit(db, user["id"], "update", "appointment", appointment_id)
            await db.commit()
        return {"ok": True}

    # ---------- Тикеты / бета / админ ----------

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
                "referrals",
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
                    (f"+{promo['months']} months", f"+{promo['months']} months", user["id"]),
                )
            elif promo["bonus_days"]:
                await db.execute(
                    "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
                    "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
                    "ELSE datetime('now', ?) END WHERE id=?",
                    (f"+{promo['bonus_days']} days", f"+{promo['bonus_days']} days", user["id"]),
                )
            await db.commit()
        if bot:
            try:
                await bot.send_message(
                    user["telegram_id"],
                    f"✅ Промокод <b>{code}</b> активирован. Подписка продлена.",
                )
            except Exception:
                log.exception("Promo notify failed")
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
            cur = await db.execute("SELECT telegram_id FROM users WHERE id=?", (target_id,))
            row = await cur.fetchone()
        if bot and row:
            try:
                await bot.send_message(
                    row["telegram_id"],
                    f"🎁 Вам продлили подписку на {days} дн. администратором BeautySlot.",
                )
            except Exception:
                log.exception("Gift notify failed")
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

    @app.get("/api/prices")
    async def public_prices(user=Depends(current_user)):
        async with db_connection() as db:
            prices = await get_prices(db)
        return {
            "prices": prices,
            "bot_username": settings.bot_username,
        }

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

    # ---------- Расходники / аналитика / аудит ----------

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
                "INSERT INTO materials(owner_id,name,unit,quantity,price_per_unit,min_quantity) VALUES(?,?,?,?,?,?)",
                (
                    user["id"],
                    payload.name.strip(),
                    payload.unit.strip() or "шт.",
                    payload.quantity,
                    payload.price_per_unit,
                    payload.min_quantity,
                ),
            )
            mid = cur.lastrowid
            await audit(db, user["id"], "create", "material", mid, payload.name)
            await db.commit()
            return {"id": mid, "ok": True}

    @app.put("/api/materials/{material_id}")
    async def update_material(
        material_id: int, payload: MaterialIn, user=Depends(active_user)
    ):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE materials SET name=?,unit=?,quantity=?,price_per_unit=?,min_quantity=? WHERE id=? AND owner_id=?",
                (
                    payload.name.strip(),
                    payload.unit.strip() or "шт.",
                    payload.quantity,
                    payload.price_per_unit,
                    payload.min_quantity,
                    material_id,
                    user["id"],
                ),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Расходник не найден")
            await audit(db, user["id"], "update", "material", material_id)
            await db.commit()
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
            await audit(db, user["id"], "delete", "material", material_id)
            await db.commit()
        return {"ok": True}

    @app.post("/api/materials/{material_id}/use")
    async def use_material(material_id: int, payload: dict, user=Depends(active_user)):
        qty = float(payload.get("quantity", 0))
        if qty <= 0:
            raise HTTPException(400, "Количество должно быть больше 0")
        appointment_id = payload.get("appointment_id")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT name,quantity,min_quantity,unit FROM materials WHERE id=? AND owner_id=?",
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
            await audit(db, user["id"], "use", "material", material_id, f"{qty} {row['unit']}")
            await db.commit()
            new_qty = row["quantity"] - qty
            if settings.low_stock_notify and bot and new_qty <= (row["min_quantity"] or 0):
                try:
                    cur = await db.execute("SELECT telegram_id FROM users WHERE id=?", (user["id"],))
                    u = await cur.fetchone()
                    if u:
                        await bot.send_message(
                            u["telegram_id"],
                            f"⚠️ Расходник <b>{row['name']}</b> заканчивается: осталось {new_qty} {row['unit']}.",
                        )
                except Exception:
                    log.exception("Low stock notify failed")
        return {"ok": True, "remaining": new_qty}

    @app.post("/api/appointments/{appointment_id}/use-materials")
    async def use_materials_for_appointment(appointment_id: int, payload: dict, user=Depends(active_user)):
        items = payload.get("items") or []
        if not isinstance(items, list) or not items:
            raise HTTPException(400, "Нет позиций для списания")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id FROM appointments WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            if not await cur.fetchone():
                raise HTTPException(404, "Запись не найдена")
            for it in items:
                try:
                    mid = int(it["material_id"])
                    qty = float(it["quantity"])
                except Exception:
                    continue
                if qty <= 0:
                    continue
                cur = await db.execute(
                    "SELECT name,quantity,min_quantity,unit FROM materials WHERE id=? AND owner_id=?",
                    (mid, user["id"]),
                )
                row = await cur.fetchone()
                if not row:
                    continue
                if row["quantity"] < qty:
                    raise HTTPException(409, f"На складе осталось {row['quantity']} ({row['name']})")
                await db.execute("UPDATE materials SET quantity=quantity-? WHERE id=?", (qty, mid))
                await db.execute(
                    "INSERT INTO material_usage(owner_id,material_id,appointment_id,quantity) VALUES(?,?,?,?)",
                    (user["id"], mid, appointment_id, qty),
                )
            await audit(db, user["id"], "use_materials", "appointment", appointment_id)
            await db.commit()
        return {"ok": True}

    @app.get("/api/analytics")
    async def analytics(
        period: str = "30",
        date_from: str = "",
        date_to: str = "",
        user=Depends(active_user),
    ):
        async with db_connection() as db:
            now = datetime.utcnow()
            if period == "7":
                since = (now - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
                until = None
                period_days = 7
            elif period == "90":
                since = (now - timedelta(days=90)).strftime("%Y-%m-%d %H:%M:%S")
                until = None
                period_days = 90
            elif period == "all":
                since = None
                until = None
                period_days = None
            elif period == "custom" and date_from and date_to:
                try:
                    df = datetime.fromisoformat(date_from)
                    dt = datetime.fromisoformat(date_to)
                except ValueError:
                    raise HTTPException(400, "Некорректный диапазон дат")
                since = df.strftime("%Y-%m-%d %H:%M:%S")
                until = dt.strftime("%Y-%m-%d %H:%M:%S")
                period_days = (dt - df).days
            else:
                since = (now - timedelta(days=30)).strftime("%Y-%m-%d %H:%M:%S")
                until = None
                period_days = 30

            where = "owner_id=?"
            params = [user["id"]]
            if since:
                where += " AND starts_at>=?"
                params.append(since)
            if until:
                where += " AND starts_at<=?"
                params.append(until)

            cur = await db.execute(
                f"SELECT COUNT(*) n FROM appointments WHERE {where} AND status='booked'",
                tuple(params),
            )
            appointments_booked = (await cur.fetchone())["n"]
            cur = await db.execute(
                f"SELECT COUNT(*) n FROM appointments WHERE {where} AND status='done'",
                tuple(params),
            )
            appointments_done = (await cur.fetchone())["n"]
            cur = await db.execute(
                f"SELECT COUNT(*) n FROM appointments WHERE {where} AND status='cancelled'",
                tuple(params),
            )
            appointments_cancelled = (await cur.fetchone())["n"]
            cur = await db.execute(
                f"SELECT COALESCE(SUM(s.price),0) total FROM appointments a "
                f"LEFT JOIN services s ON s.id=a.service_id WHERE a.{where} AND a.status IN ('booked','done')",
                tuple(params),
            )
            estimated_revenue = (await cur.fetchone())["total"]
            cur = await db.execute(
                f"SELECT COALESCE(SUM(paid_amount),0) total FROM appointments WHERE {where}",
                tuple(params),
            )
            paid_revenue = (await cur.fetchone())["total"]
            cur = await db.execute(
                f"SELECT s.title,COUNT(*) n FROM appointments a JOIN services s ON s.id=a.service_id "
                f"WHERE a.{where} AND a.status IN ('booked','done') GROUP BY s.id ORDER BY n DESC LIMIT 5",
                tuple(params),
            )
            popular_services = [dict(r) for r in await cur.fetchall()]
            cur = await db.execute(
                f"SELECT c.name,COUNT(*) n,COALESCE(SUM(a.paid_amount),0) paid FROM appointments a "
                f"JOIN clients c ON c.id=a.client_id WHERE a.{where} AND a.status IN ('booked','done') "
                f"GROUP BY c.id ORDER BY n DESC LIMIT 5",
                tuple(params),
            )
            top_clients = [dict(r) for r in await cur.fetchall()]

            mu_where = "u.owner_id=?"
            mu_params = [user["id"]]
            if since:
                mu_where += " AND u.created_at>=?"
                mu_params.append(since)
            if until:
                mu_where += " AND u.created_at<=?"
                mu_params.append(until)
            cur = await db.execute(
                f"SELECT m.name,m.unit,COALESCE(SUM(u.quantity),0) qty,"
                f"COALESCE(SUM(u.quantity*m.price_per_unit),0) cost "
                f"FROM material_usage u JOIN materials m ON m.id=u.material_id "
                f"WHERE {mu_where} GROUP BY m.id ORDER BY cost DESC LIMIT 10",
                tuple(mu_params),
            )
            materials_used = [dict(r) for r in await cur.fetchall()]
            materials_cost = sum(int(r["cost"] or 0) for r in materials_used)

            cur = await db.execute(
                "SELECT COUNT(*) n FROM clients WHERE owner_id=?", (user["id"],)
            )
            clients_total = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COALESCE(SUM(debt_amount),0) total FROM clients WHERE owner_id=?",
                (user["id"],),
            )
            debt_total = (await cur.fetchone())["total"]

            # Загрузка по дням недели
            cur = await db.execute(
                f"SELECT strftime('%w', starts_at) dow, COUNT(*) n FROM appointments "
                f"WHERE {where} AND status IN ('booked','done') GROUP BY dow",
                tuple(params),
            )
            dow_rows = {int(r["dow"]): r["n"] for r in await cur.fetchall()}
            dow_names = ["Вс", "Пн", "Вт", "Ср", "Чт", "Пт", "Сб"]
            by_weekday = [{"day": dow_names[i], "count": dow_rows.get(i, 0)} for i in range(7)]

        return {
            "period": period,
            "period_days": period_days,
            "appointments": appointments_booked,
            "done": appointments_done,
            "cancelled": appointments_cancelled,
            "clients": clients_total,
            "estimated_revenue": estimated_revenue,
            "paid_revenue": paid_revenue,
            "materials_used": materials_used,
            "materials_cost": materials_cost,
            "profit_estimate": paid_revenue - materials_cost,
            "popular_services": popular_services,
            "top_clients": top_clients,
            "by_weekday": by_weekday,
            "debt_total": debt_total,
            "note": "Оценка по стоимости услуг в активных записях, не является бухгалтерской выручкой.",
        }

    @app.get("/api/audit")
    async def audit_list(limit: int = 100, user=Depends(active_user)):
        limit = max(1, min(limit, 300))
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id,action,entity,entity_id,details,created_at FROM audit_log "
                "WHERE owner_id=? ORDER BY id DESC LIMIT ?",
                (user["id"], limit),
            )
            return [dict(r) for r in await cur.fetchall()]

    return app
