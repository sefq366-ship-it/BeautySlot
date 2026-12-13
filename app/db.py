from datetime import datetime, timedelta
import os
import sqlite3
from typing import Optional
import aiosqlite
from app.config import settings

SCHEMA = """
PRAGMA foreign_keys=ON;
PRAGMA journal_mode=WAL;

CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    telegram_id INTEGER UNIQUE NOT NULL,
    username TEXT,
    full_name TEXT NOT NULL DEFAULT '',
    phone TEXT NOT NULL DEFAULT '',
    specialty TEXT NOT NULL DEFAULT '',
    work_schedule TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT 'master',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    trial_used INTEGER NOT NULL DEFAULT 0,
    subscription_until TEXT,
    referred_by INTEGER,
    referral_rewarded INTEGER NOT NULL DEFAULT 0,
    is_blocked INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS categories(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER,
    title TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS services(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    category TEXT NOT NULL DEFAULT 'Другое',
    title TEXT NOT NULL,
    price INTEGER NOT NULL DEFAULT 0,
    duration INTEGER NOT NULL DEFAULT 60,
    active INTEGER NOT NULL DEFAULT 1,
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS clients(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    phone TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS appointments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    client_id INTEGER NOT NULL,
    service_id INTEGER,
    starts_at TEXT NOT NULL,
    ends_at TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'booked',
    notes TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE,
    FOREIGN KEY(client_id) REFERENCES clients(id) ON DELETE CASCADE,
    FOREIGN KEY(service_id) REFERENCES services(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS payments(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    telegram_charge_id TEXT UNIQUE NOT NULL,
    amount INTEGER NOT NULL,
    currency TEXT NOT NULL,
    months INTEGER NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tickets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    message TEXT NOT NULL,
    status TEXT DEFAULT 'open',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS beta_feedback(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL,
    payload TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS settings(
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS promo_codes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT UNIQUE NOT NULL,
    months INTEGER NOT NULL DEFAULT 0,
    bonus_days INTEGER NOT NULL DEFAULT 0,
    max_uses INTEGER NOT NULL DEFAULT 1,
    uses INTEGER NOT NULL DEFAULT 0,
    active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS promo_redemptions(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    promo_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(promo_id, user_id),
    FOREIGN KEY(promo_id) REFERENCES promo_codes(id) ON DELETE CASCADE,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_clients_owner ON clients(owner_id);
CREATE INDEX IF NOT EXISTS idx_services_owner ON services(owner_id);
CREATE INDEX IF NOT EXISTS idx_appointments_owner_date ON appointments(owner_id, starts_at);
"""


async def _ensure_user_columns(db: aiosqlite.Connection) -> None:
    cur = await db.execute("PRAGMA table_info(users)")
    existing = {row["name"] for row in await cur.fetchall()}
    migrations = {
        "phone": "ALTER TABLE users ADD COLUMN phone TEXT NOT NULL DEFAULT ''",
        "specialty": "ALTER TABLE users ADD COLUMN specialty TEXT NOT NULL DEFAULT ''",
        "work_schedule": "ALTER TABLE users ADD COLUMN work_schedule TEXT NOT NULL DEFAULT ''",
    }
    for col, sql in migrations.items():
        if col not in existing:
            await db.execute(sql)


async def connect() -> aiosqlite.Connection:
    os.makedirs(os.path.dirname(settings.db_path) or ".", exist_ok=True)
    db = await aiosqlite.connect(settings.db_path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.execute("PRAGMA journal_mode=WAL")
    return db


async def init_db() -> None:
    db = await connect()
    try:
        await db.executescript(SCHEMA)
        await _ensure_user_columns(db)
        await db.commit()
    finally:
        await db.close()


async def extend_subscription_db(user_id: int, months: int = 0, days: int = 0) -> str:
    async with await connect() as db:
        cur = await db.execute("SELECT subscription_until FROM users WHERE id=?", (user_id,))
        row = await cur.fetchone()
        now = datetime.utcnow()
        base = now
        if row and row["subscription_until"]:
            try:
                parsed = datetime.fromisoformat(str(row["subscription_until"]).replace("Z", "+00:00"))
                if parsed.tzinfo is not None:
                    parsed = parsed.replace(tzinfo=None)
                if parsed > now:
                    base = parsed
            except ValueError:
                base = now

        total_days = int(days) + int(months) * 30
        new_until = (base + timedelta(days=max(0, total_days))).strftime("%Y-%m-%d %H:%M:%S")
        await db.execute("UPDATE users SET subscription_until=? WHERE id=?", (new_until, user_id))
        await db.commit()
        return new_until


def create_sqlite_backup_sync(target_path: Optional[str] = None) -> str:
    os.makedirs(settings.backup_dir, exist_ok=True)
    if not target_path:
        stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        target_path = os.path.join(settings.backup_dir, f"beautyslot_backup_{stamp}.db")

    src = sqlite3.connect(settings.db_path)
    dst = sqlite3.connect(target_path)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()

    try:
        files = sorted(
            [
                os.path.join(settings.backup_dir, name)
                for name in os.listdir(settings.backup_dir)
                if name.endswith(".db")
            ]
        )
        for old in files[:-40]:
            os.remove(old)
    except Exception:
        pass

    return target_path