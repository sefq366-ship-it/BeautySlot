import os
import sqlite3
import aiosqlite
from app.config import settings

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    full_name TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    referral_code TEXT UNIQUE,
    referred_by INTEGER DEFAULT NULL,
    discount_balance INTEGER DEFAULT 0,
    referrals_count INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS masters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    specialty TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    work_schedule TEXT DEFAULT 'Пн-Сб 10:00–20:00',
    is_active INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS procedures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    category TEXT DEFAULT 'Основные услуги',
    duration_min INTEGER DEFAULT 60,
    price REAL DEFAULT 0,
    description TEXT DEFAULT '',
    is_active INTEGER DEFAULT 1,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS clients (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER DEFAULT NULL,
    full_name TEXT NOT NULL,
    phone TEXT NOT NULL,
    telegram_username TEXT DEFAULT '',
    master_id INTEGER DEFAULT NULL,
    procedure_id INTEGER DEFAULT NULL,
    appointment_date TEXT DEFAULT '',
    appointment_time TEXT DEFAULT '',
    promo_code_used TEXT DEFAULT '',
    discount_percent INTEGER DEFAULT 0,
    notes TEXT DEFAULT '',
    status TEXT DEFAULT 'new',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (master_id) REFERENCES masters(id) ON DELETE SET NULL,
    FOREIGN KEY (procedure_id) REFERENCES procedures(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS support_tickets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER DEFAULT NULL,
    sender_name TEXT NOT NULL,
    contact TEXT DEFAULT '',
    message TEXT NOT NULL,
    status TEXT DEFAULT 'open',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS referral_usages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inviter_telegram_id INTEGER NOT NULL,
    invitee_telegram_id INTEGER DEFAULT NULL,
    invitee_phone TEXT DEFAULT '',
    promo_code TEXT NOT NULL,
    inviter_discount INTEGER DEFAULT 15,
    invitee_discount INTEGER DEFAULT 10,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""


async def get_db() -> aiosqlite.Connection:
    db = await aiosqlite.connect(settings.DB_PATH)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON;")
    return db


async def init_db() -> None:
    os.makedirs(os.path.dirname(settings.DB_PATH) or ".", exist_ok=True)
    db = await get_db()
    try:
        await db.executescript(SCHEMA_SQL)
        cur = await db.execute("SELECT COUNT(*) as cnt FROM masters")
        row = await cur.fetchone()
        if row["cnt"] == 0:
            await db.execute(
                "INSERT INTO masters (name, specialty, phone, work_schedule, is_active) VALUES (?, ?, ?, ?, 1)",
                ("Анна Смирнова", "Топ-мастер / Косметолог-эстетист", "+79990000001", "Вт-Вс 10:00–20:00"),
            )
            await db.execute(
                "INSERT INTO masters (name, specialty, phone, work_schedule, is_active) VALUES (?, ?, ?, ?, 1)",
                ("Елена Волкова", "Мастер маникюра и педикюра", "+79990000002", "Пн-Пт 09:00–19:00"),
            )

        cur = await db.execute("SELECT COUNT(*) as cnt FROM procedures")
        row = await cur.fetchone()
        if row["cnt"] == 0:
            seed_procs = [
                ("Комбинированный маникюр с покрытием", "Ногтевой сервис", 90, 2500, "Снятие, маникюр, выравнивание и покрытие гель-лаком"),
                ("Ламинирование ресниц + окрашивание", "Брови и ресницы", 60, 2200, "Лифтинг, питание составами и стойкое окрашивание"),
                ("Архитектура и окрашивание бровей", "Брови и ресницы", 45, 1500, "Коррекция воском/пинцетом и окрашивание краской или хной"),
                ("Ультразвуковая чистка лица", "Косметология", 75, 3500, "Деликатное очищение пор, увлажняющая маска"),
                ("Педикюр SMART с покрытием", "Ногтевой сервис", 90, 3200, "Обработка стоп дисками SMART + покрытие"),
            ]
            await db.executemany(
                "INSERT INTO procedures (title, category, duration_min, price, description) VALUES (?, ?, ?, ?, ?)",
                seed_procs,
            )
        await db.commit()
    finally:
        await db.close()


def create_sqlite_backup_sync(backup_path: str) -> str:
    os.makedirs(os.path.dirname(backup_path) or ".", exist_ok=True)
    src = sqlite3.connect(settings.DB_PATH)
    dst = sqlite3.connect(backup_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return backup_path
