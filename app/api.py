from contextlib import asynccontextmanager
from datetime import datetime
import json
import logging
import asyncio
from urllib import error as url_error
from urllib import request as url_request
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from app.auth import active_user, current_user, is_admin_telegram_id, require_admin
from app.config import settings
from app.db import connect, extend_subscription_db
from app.services import build_messenger_links, send_backup_to_main_admin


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


class MasterProfileIn(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(default="", max_length=40)
    specialty: str = Field(default="", max_length=160)
    work_schedule: str = Field(default="", max_length=160)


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


class TicketIn(BaseModel):
    message: str = Field(min_length=3, max_length=4000)


class BetaIn(BaseModel):
    payload: dict


def _parse_iso(dt_str: str) -> datetime:
    cleaned = str(dt_str).strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is not None:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt


async def _notify_main_admin(bot, text: str) -> None:
    target = settings.primary_admin_id
    if bot and target:
        try:
            await bot.send_message(chat_id=target, text=text, parse_mode="HTML")
        except Exception:
            log.exception("Failed to send notification to main admin")


def _post_groq_sync(api_key: str, model: str, prompt: str) -> str:
    body = json.dumps(
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
            "max_tokens": 250,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = url_request.Request(
        "https://api.groq.com/openai/v1/chat/completions",
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "BeautySlot/1.1",
        },
        method="POST",
    )
    try:
        with url_request.urlopen(req, timeout=35) as resp:
            raw = resp.read().decode("utf-8")
            parsed = json.loads(raw)
            return parsed["choices"][0]["message"]["content"]
    except url_error.HTTPError as exc:
        raise RuntimeError(f"Groq HTTP {exc.code}") from exc
    except Exception as exc:
        raise RuntimeError("Groq request failed") from exc


def build_api(bot=None):
    app = FastAPI(title="BeautySlot API", version="1.1.0")
    app.state.bot = bot

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception):
        log.exception("Unhandled API error path=%s", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Internal server error"})

    @app.get("/health")
    async def health():
        async with db_connection() as db:
            await db.execute("SELECT 1")
        return {"status": "ok", "service": "beautyslot"}

    @app.get("/api/me")
    async def me(user=Depends(current_user)):
        async with db_connection() as db:
            cur = await db.execute("SELECT COUNT(*) AS n FROM clients WHERE owner_id=?", (user["id"],))
            clients_cnt = (await cur.fetchone())["n"]
            cur = await db.execute(
                "SELECT COUNT(*) AS n FROM appointments WHERE owner_id=? AND date(starts_at)=date('now','localtime') AND status='booked'",
                (user["id"],),
            )
            today_cnt = (await cur.fetchone())["n"]
            cur = await db.execute("SELECT COUNT(*) AS n FROM services WHERE owner_id=? AND active=1", (user["id"],))
            services_cnt = (await cur.fetchone())["n"]

        return {
            "id": user["id"],
            "telegram_id": user["telegram_id"],
            "name": user["full_name"],
            "username": user["username"],
            "phone": user.get("phone") or "",
            "specialty": user.get("specialty") or "",
            "work_schedule": user.get("work_schedule") or "",
            "subscription_until": user["subscription_until"],
            "clients": clients_cnt,
            "today_appointments": today_cnt,
            "services": services_cnt,
            "is_admin": is_admin_telegram_id(user["telegram_id"]),
        }

    @app.put("/api/me/profile")
    async def update_profile(payload: MasterProfileIn, user=Depends(current_user)):
        async with db_connection() as db:
            await db.execute(
                "UPDATE users SET full_name=?, phone=?, specialty=?, work_schedule=? WHERE id=?",
                (
                    payload.full_name.strip(),
                    payload.phone.strip(),
                    payload.specialty.strip(),
                    payload.work_schedule.strip(),
                    user["id"],
                ),
            )
            await db.commit()
        return {"ok": True}

    @app.get("/api/referral")
    async def referral(request: Request, user=Depends(current_user)):
        bot_user = settings.bot_username
        if not bot_user and getattr(request.app.state, "bot", None):
            try:
                bot_user = (await request.app.state.bot.me()).username or ""
            except Exception:
                bot_user = ""
        async with db_connection() as db:
            cur = await db.execute("SELECT COUNT(*) AS n FROM users WHERE referred_by=?", (user["id"],))
            invited = (await cur.fetchone())["n"]
        return {
            "referral_link": f"https://t.me/{bot_user}?start=ref_{user['id']}" if bot_user else "",
            "bonus_days": settings.referral_bonus_days,
            "invited_count": invited,
        }

    @app.get("/api/categories")
    async def categories(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT title FROM categories WHERE owner_id IS NULL OR owner_id=? ORDER BY is_default DESC, title",
                (user["id"],),
            )
            custom = [r["title"] for r in await cur.fetchall()]
        return list(dict.fromkeys(DEFAULT_CATEGORIES + custom))

    @app.post("/api/categories")
    async def add_category(payload: dict, user=Depends(active_user)):
        title = str(payload.get("title", "")).strip()[:100]
        if len(title) < 2:
            raise HTTPException(400, "Название категории слишком короткое")
        async with db_connection() as db:
            await db.execute("INSERT INTO categories(owner_id, title) VALUES(?, ?)", (user["id"], title))
            await db.commit()
        return {"ok": True}

    @app.get("/api/clients")
    async def clients(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id, name, phone, notes, created_at FROM clients WHERE owner_id=? ORDER BY name",
                (user["id"],),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        for item in rows:
            item["links"] = build_messenger_links(item.get("phone") or "", item.get("name") or "")
        return rows

    @app.post("/api/clients")
    async def create_client(payload: ClientIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO clients(owner_id, name, phone, notes) VALUES(?, ?, ?, ?)",
                (user["id"], payload.name.strip(), payload.phone.strip(), payload.notes.strip()),
            )
            await db.commit()
            return {"id": cur.lastrowid, "ok": True}

    @app.put("/api/clients/{client_id}")
    async def update_client(client_id: int, payload: ClientIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE clients SET name=?, phone=?, notes=? WHERE id=? AND owner_id=?",
                (payload.name.strip(), payload.phone.strip(), payload.notes.strip(), client_id, user["id"]),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Клиент не найден")
        return {"ok": True}

    @app.delete("/api/clients/{client_id}")
    async def delete_client(client_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute("DELETE FROM clients WHERE id=? AND owner_id=?", (client_id, user["id"]))
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Клиент не найден")
        return {"ok": True}

    @app.get("/api/services")
    async def services(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT id, title, category, price, duration FROM services WHERE owner_id=? AND active=1 ORDER BY title",
                (user["id"],),
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.post("/api/services")
    async def create_service(payload: ServiceIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO services(owner_id, title, category, price, duration) VALUES(?, ?, ?, ?, ?)",
                (user["id"], payload.title.strip(), payload.category.strip() or "Другое", payload.price, payload.duration),
            )
            await db.commit()
            return {"id": cur.lastrowid, "ok": True}

    @app.put("/api/services/{service_id}")
    async def update_service(service_id: int, payload: ServiceIn, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE services SET title=?, category=?, price=?, duration=? WHERE id=? AND owner_id=? AND active=1",
                (
                    payload.title.strip(),
                    payload.category.strip() or "Другое",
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
                """
                SELECT a.id, a.client_id, c.name AS client_name, c.phone AS client_phone,
                       a.service_id, s.title AS service_title, a.starts_at, a.ends_at, a.status, a.notes
                FROM appointments a
                JOIN clients c ON c.id=a.client_id
                LEFT JOIN services s ON s.id=a.service_id
                WHERE a.owner_id=?
                ORDER BY a.starts_at DESC
                LIMIT 300
                """,
                (user["id"],),
            )
            rows = [dict(r) for r in await cur.fetchall()]
        for item in rows:
            item["links"] = build_messenger_links(item.get("client_phone") or "", item.get("client_name") or "")
        return rows

    @app.post("/api/appointments")
    async def create_appointment(payload: AppointmentIn, user=Depends(active_user)):
        try:
            start = _parse_iso(payload.starts_at)
            end = _parse_iso(payload.ends_at)
        except ValueError:
            raise HTTPException(400, "Некорректный формат даты/времени")
        if end <= start:
            raise HTTPException(400, "Время окончания должно быть позже времени начала")

        start_iso = start.isoformat()
        end_iso = end.isoformat()

        async with db_connection() as db:
            cur = await db.execute("SELECT id FROM clients WHERE id=? AND owner_id=?", (payload.client_id, user["id"]))
            if not await cur.fetchone():
                raise HTTPException(404, "Клиент не найден")
            if payload.service_id:
                cur = await db.execute(
                    "SELECT id FROM services WHERE id=? AND owner_id=? AND active=1",
                    (payload.service_id, user["id"]),
                )
                if not await cur.fetchone():
                    raise HTTPException(404, "Услуга не найдена")
            cur = await db.execute(
                "SELECT id FROM appointments WHERE owner_id=? AND status='booked' AND starts_at < ? AND ends_at > ?",
                (user["id"], end_iso, start_iso),
            )
            if await cur.fetchone():
                raise HTTPException(409, "Это время пересекается с другой записью")
            cur = await db.execute(
                "INSERT INTO appointments(owner_id, client_id, service_id, starts_at, ends_at, notes) VALUES(?, ?, ?, ?, ?, ?)",
                (user["id"], payload.client_id, payload.service_id, start_iso, end_iso, payload.notes.strip()),
            )
            await db.commit()
            return {"id": cur.lastrowid, "ok": True}

    @app.patch("/api/appointments/{appointment_id}/cancel")
    async def cancel_appointment(appointment_id: int, user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "UPDATE appointments SET status='cancelled' WHERE id=? AND owner_id=?",
                (appointment_id, user["id"]),
            )
            await db.commit()
            if not cur.rowcount:
                raise HTTPException(404, "Запись не найдена")
        return {"ok": True}

    @app.post("/api/tickets")
    async def ticket(payload: TicketIn, request: Request, user=Depends(active_user)):
        msg = payload.message.strip()
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO tickets(owner_id, message) VALUES(?, ?)",
                (user["id"], msg),
            )
            ticket_id = cur.lastrowid
            await db.commit()

        await _notify_main_admin(
            getattr(request.app.state, "bot", None),
            f"🆘 <b>Обращение в поддержку #{ticket_id}</b>\n"
            f"Мастер: <b>{user.get('full_name') or '—'}</b> (TG ID: <code>{user['telegram_id']}</code>)\n"
            f"Сообщение:\n{msg}",
        )
        return {"ok": True, "id": ticket_id}

    @app.post("/api/beta-feedback")
    async def beta(payload: BetaIn, request: Request, user=Depends(active_user)):
        serialized = json.dumps(payload.payload, ensure_ascii=False)
        async with db_connection() as db:
            cur = await db.execute(
                "INSERT INTO beta_feedback(owner_id, payload) VALUES(?, ?)",
                (user["id"], serialized),
            )
            fb_id = cur.lastrowid
            await db.commit()

        tester = str(payload.payload.get("tester") or user.get("full_name") or user["telegram_id"])
        comments = str(payload.payload.get("comments") or "").strip()
        ideas = str(payload.payload.get("ideas") or "").strip()
        await _notify_main_admin(
            getattr(request.app.state, "bot", None),
            f"🧪 <b>Отчёт бета-теста #{fb_id}</b>\n"
            f"Тестировщик: <b>{tester}</b> (TG ID: <code>{user['telegram_id']}</code>)\n"
            f"Замечания: {comments or '—'}\n"
            f"Идеи: {ideas or '—'}",
        )
        return {"ok": True, "id": fb_id}

    @app.get("/api/admin/beta-feedback")
    async def admin_beta_feedback(limit: int = 100, admin_user=Depends(require_admin)):
        limit = max(1, min(limit, 500))
        async with db_connection() as db:
            cur = await db.execute(
                """
                SELECT b.id, b.payload, b.created_at, u.telegram_id, u.username, u.full_name
                FROM beta_feedback b
                JOIN users u ON u.id=b.owner_id
                ORDER BY b.id DESC LIMIT ?
                """,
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
    async def admin_overview(admin_user=Depends(require_admin)):
        async with db_connection() as db:
            result = {}
            for table in ("users", "clients", "services", "appointments", "payments", "tickets", "beta_feedback"):
                cur = await db.execute(f"SELECT COUNT(*) AS n FROM {table}")
                result[table] = (await cur.fetchone())["n"]
        return result

    @app.post("/api/admin/backup")
    async def admin_trigger_backup(request: Request, admin_user=Depends(require_admin)):
        bot_instance = getattr(request.app.state, "bot", None)
        path = await send_backup_to_main_admin(bot_instance, reason=f"Ручной бэкап (админ {admin_user['telegram_id']})")
        if not path:
            raise HTTPException(404, "Файл базы данных не найден")
        return {"ok": True, "message": "Бэкап отправлен главному администратору в бот"}

    @app.post("/api/redeem")
    async def redeem_promo(payload: dict, user=Depends(current_user)):
        code = str(payload.get("code", "")).strip().upper()
        if not code:
            raise HTTPException(400, "Введите промокод")
        async with db_connection() as db:
            cur = await db.execute("SELECT * FROM promo_codes WHERE code=? AND active=1", (code,))
            promo = await cur.fetchone()
            if not promo or promo["uses"] >= promo["max_uses"]:
                raise HTTPException(404, "Промокод недействителен или лимит исчерпан")
            try:
                await db.execute(
                    "INSERT INTO promo_redemptions(promo_id, user_id) VALUES(?, ?)",
                    (promo["id"], user["id"]),
                )
            except Exception:
                raise HTTPException(409, "Вы уже использовали этот промокод")
            await db.execute("UPDATE promo_codes SET uses=uses+1 WHERE id=?", (promo["id"],))
            await db.commit()

        await extend_subscription_db(
            user_id=user["id"],
            months=int(promo["months"] or 0),
            days=int(promo["bonus_days"] or 0),
        )
        return {"ok": True, "message": "Промокод активирован"}

    @app.post("/api/admin/promocodes")
    async def create_promo(payload: dict, admin_user=Depends(require_admin)):
        code = str(payload.get("code", "")).strip().upper()
        months = int(payload.get("months", 0))
        days = int(payload.get("bonus_days", 0))
        max_uses = int(payload.get("max_uses", 1))
        if len(code) < 3 or len(code) > 40 or months < 0 or days < 0 or (months == 0 and days == 0) or max_uses < 1:
            raise HTTPException(400, "Некорректные параметры промокода")
        async with db_connection() as db:
            try:
                await db.execute(
                    "INSERT INTO promo_codes(code, months, bonus_days, max_uses) VALUES(?, ?, ?, ?)",
                    (code, months, days, max_uses),
                )
                await db.commit()
            except Exception:
                raise HTTPException(409, "Такой промокод уже существует")
        return {"ok": True}

    @app.post("/api/admin/users/{target_id}/gift")
    async def gift_subscription(target_id: int, payload: dict, admin_user=Depends(require_admin)):
        days = int(payload.get("days", 0))
        if days < 1 or days > 3650:
            raise HTTPException(400, "Количество дней должно быть от 1 до 3650")
        async with db_connection() as db:
            cur = await db.execute("SELECT id FROM users WHERE id=?", (target_id,))
            if not await cur.fetchone():
                raise HTTPException(404, "Пользователь не найден")
        await extend_subscription_db(user_id=target_id, days=days)
        return {"ok": True}

    @app.get("/api/admin/tickets")
    async def admin_tickets(admin_user=Depends(require_admin)):
        async with db_connection() as db:
            cur = await db.execute(
                """
                SELECT t.id, t.owner_id, u.telegram_id, u.full_name, t.message, t.status, t.created_at
                FROM tickets t
                JOIN users u ON u.id=t.owner_id
                ORDER BY t.id DESC LIMIT 300
                """
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.get("/api/admin/users")
    async def admin_users(admin_user=Depends(require_admin)):
        async with db_connection() as db:
            cur = await db.execute(
                """
                SELECT id, telegram_id, username, full_name, phone, specialty, created_at, subscription_until, is_blocked
                FROM users ORDER BY id DESC LIMIT 500
                """
            )
            return [dict(r) for r in await cur.fetchall()]

    @app.get("/api/analytics")
    async def analytics(user=Depends(active_user)):
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT COUNT(*) AS n FROM appointments WHERE owner_id=? AND status='booked' AND starts_at>=datetime('now','-30 days')",
                (user["id"],),
            )
            appointments_count = (await cur.fetchone())["n"]
            cur = await db.execute("SELECT COUNT(*) AS n FROM clients WHERE owner_id=?", (user["id"],))
            clients_count = (await cur.fetchone())["n"]
            cur = await db.execute("SELECT COUNT(*) AS n FROM services WHERE owner_id=? AND active=1", (user["id"],))
            services_count = (await cur.fetchone())["n"]
            cur = await db.execute(
                """
                SELECT COALESCE(SUM(s.price), 0) AS total
                FROM appointments a
                LEFT JOIN services s ON s.id=a.service_id
                WHERE a.owner_id=? AND a.status='booked' AND a.starts_at>=datetime('now','-30 days')
                """,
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
            raise HTTPException(503, "ИИ-аналитика не настроена: добавьте GROQ_API_KEY в Environment")
        async with db_connection() as db:
            cur = await db.execute(
                "SELECT COUNT(*) AS n FROM appointments WHERE owner_id=? AND status='booked' AND starts_at>=datetime('now','-30 days')",
                (user["id"],),
            )
            appt = (await cur.fetchone())["n"]
            cur = await db.execute("SELECT COUNT(*) AS n FROM clients WHERE owner_id=?", (user["id"],))
            clients_total = (await cur.fetchone())["n"]
            cur = await db.execute(
                """
                SELECT COALESCE(SUM(s.price), 0) AS total
                FROM appointments a
                LEFT JOIN services s ON s.id=a.service_id
                WHERE a.owner_id=? AND a.status='booked' AND a.starts_at>=datetime('now','-30 days')
                """,
                (user["id"],),
            )
            revenue = (await cur.fetchone())["total"]
            cur = await db.execute(
                """
                SELECT s.title, COUNT(*) AS n
                FROM appointments a
                JOIN services s ON s.id=a.service_id
                WHERE a.owner_id=? AND a.status='booked' AND a.starts_at>=datetime('now','-30 days')
                GROUP BY s.id ORDER BY n DESC LIMIT 5
                """,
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
            "Дай 3 коротких вывода и 2 практические рекомендации на русском. Если данных мало, прямо скажи. "
            "Статистика JSON: " + json.dumps(summary, ensure_ascii=False)
        )
        try:
            result = await asyncio.to_thread(_post_groq_sync, settings.groq_api_key, settings.groq_model, prompt)
            return {"model": settings.groq_model, "analysis": result, "source": "aggregated statistics only"}
        except Exception:
            log.exception("Groq analytics request failed user_id=%s", user["id"])
            raise HTTPException(502, "ИИ-анализ временно недоступен. Ошибка записана в лог.")

    return app


router = build_api()