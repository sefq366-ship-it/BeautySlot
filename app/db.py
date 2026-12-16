import os
import aiosqlite
from app.config import settings

SCHEMA = '''
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 telegram_id INTEGER UNIQUE NOT NULL,
 username TEXT,
 full_name TEXT NOT NULL DEFAULT '',
 role TEXT NOT NULL DEFAULT 'master',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 trial_used INTEGER NOT NULL DEFAULT 0,
 subscription_until TEXT,
 referred_by INTEGER,
 referral_rewarded INTEGER NOT NULL DEFAULT 0,
 is_blocked INTEGER NOT NULL DEFAULT 0,
 avatar_url TEXT NOT NULL DEFAULT '',
 ref_code TEXT NOT NULL DEFAULT '',
 ref_visits INTEGER NOT NULL DEFAULT 0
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
 FOREIGN KEY(owner_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS clients(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 name TEXT NOT NULL,
 phone TEXT DEFAULT '',
 notes TEXT DEFAULT '',
 telegram_id INTEGER,
 username TEXT NOT NULL DEFAULT '',
 max_id TEXT NOT NULL DEFAULT '',
 whatsapp TEXT NOT NULL DEFAULT '',
 sms_phone TEXT NOT NULL DEFAULT '',
 tags TEXT NOT NULL DEFAULT '',
 debt_amount INTEGER NOT NULL DEFAULT 0,
 tg_hint_shown INTEGER NOT NULL DEFAULT 0,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS master_profiles(
 user_id INTEGER PRIMARY KEY,
 display_name TEXT NOT NULL DEFAULT '',
 studio_name TEXT DEFAULT '',
 specialization TEXT DEFAULT '',
 city TEXT DEFAULT '',
 phone TEXT DEFAULT '',
 photo_url TEXT DEFAULT '',
 description TEXT DEFAULT '',
 address TEXT DEFAULT '',
 channels_json TEXT NOT NULL DEFAULT '{}',
 tz_offset INTEGER NOT NULL DEFAULT 3,
 work_hours_json TEXT NOT NULL DEFAULT '{}',
 default_reminder_channel TEXT NOT NULL DEFAULT 'telegram',
 default_reminder_minutes INTEGER NOT NULL DEFAULT 60,
 profile_saved INTEGER NOT NULL DEFAULT 0,
 FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS client_contacts(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 client_id INTEGER NOT NULL,
 channel TEXT NOT NULL,
 value TEXT NOT NULL,
 FOREIGN KEY(client_id) REFERENCES clients(id) ON DELETE CASCADE,
 UNIQUE(client_id,channel)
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
 paid_amount INTEGER NOT NULL DEFAULT 0,
 paid_method TEXT NOT NULL DEFAULT '',
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id),
 FOREIGN KEY(client_id) REFERENCES clients(id)
);

CREATE TABLE IF NOT EXISTS reminders(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 appointment_id INTEGER NOT NULL,
 remind_at TEXT NOT NULL,
 channel TEXT NOT NULL,
 message TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending',
 sent_at TEXT,
 error TEXT,
 UNIQUE(appointment_id,channel),
 FOREIGN KEY(owner_id) REFERENCES users(id),
 FOREIGN KEY(appointment_id) REFERENCES appointments(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS payments(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 telegram_charge_id TEXT UNIQUE NOT NULL,
 amount INTEGER NOT NULL,
 currency TEXT NOT NULL,
 months INTEGER NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tickets(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 message TEXT NOT NULL,
 reply TEXT DEFAULT '',
 replied_at TEXT,
 status TEXT DEFAULT 'open',
 created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS beta_feedback(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 payload TEXT NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);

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
 UNIQUE(promo_id,user_id),
 FOREIGN KEY(promo_id) REFERENCES promo_codes(id),
 FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS materials(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 name TEXT NOT NULL,
 unit TEXT NOT NULL DEFAULT 'шт.',
 quantity REAL NOT NULL DEFAULT 0,
 min_quantity REAL NOT NULL DEFAULT 0,
 price_per_unit INTEGER NOT NULL DEFAULT 0,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS material_usage(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 material_id INTEGER NOT NULL,
 appointment_id INTEGER,
 quantity REAL NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id),
 FOREIGN KEY(material_id) REFERENCES materials(id) ON DELETE CASCADE,
 FOREIGN KEY(appointment_id) REFERENCES appointments(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS client_payments(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 appointment_id INTEGER,
 client_id INTEGER,
 amount INTEGER NOT NULL,
 method TEXT NOT NULL DEFAULT '',
 note TEXT DEFAULT '',
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id),
 FOREIGN KEY(appointment_id) REFERENCES appointments(id) ON DELETE SET NULL,
 FOREIGN KEY(client_id) REFERENCES clients(id) ON DELETE SET NULL
);

CREATE TABLE IF NOT EXISTS audit_log(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 action TEXT NOT NULL,
 entity TEXT NOT NULL,
 entity_id INTEGER,
 details TEXT DEFAULT '',
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS referrals(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 referrer_id INTEGER NOT NULL,
 referred_id INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'registered',
 activated_at TEXT,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(referrer_id, referred_id),
 FOREIGN KEY(referrer_id) REFERENCES users(id),
 FOREIGN KEY(referred_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS referral_rewards(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL,
 kind TEXT NOT NULL DEFAULT 'ladder',
 milestone INTEGER,
 days INTEGER NOT NULL DEFAULT 0,
 spin BOOLEAN NOT NULL DEFAULT 0,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS spin_credits(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL,
 source_referral_id INTEGER,
 used INTEGER NOT NULL DEFAULT 0,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(user_id) REFERENCES users(id),
 FOREIGN KEY(source_referral_id) REFERENCES referrals(id)
);

CREATE TABLE IF NOT EXISTS spin_history(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL,
 prize TEXT NOT NULL,
 days INTEGER NOT NULL DEFAULT 0,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS client_templates(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 owner_id INTEGER NOT NULL,
 title TEXT NOT NULL DEFAULT '',
 body TEXT NOT NULL,
 created_at TEXT DEFAULT CURRENT_TIMESTAMP,
 FOREIGN KEY(owner_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS subscription_notifications(
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 user_id INTEGER NOT NULL,
 kind TEXT NOT NULL,
 sent_at TEXT DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(user_id, kind),
 FOREIGN KEY(user_id) REFERENCES users(id)
);

CREATE INDEX IF NOT EXISTS idx_clients_owner ON clients(owner_id);
CREATE INDEX IF NOT EXISTS idx_services_owner ON services(owner_id);
CREATE INDEX IF NOT EXISTS idx_appointments_owner_date ON appointments(owner_id, starts_at);
CREATE INDEX IF NOT EXISTS idx_materials_owner ON materials(owner_id);
CREATE INDEX IF NOT EXISTS idx_client_payments_owner ON client_payments(owner_id);
CREATE INDEX IF NOT EXISTS idx_audit_owner ON audit_log(owner_id);
CREATE INDEX IF NOT EXISTS idx_referrals_referrer ON referrals(referrer_id);
CREATE INDEX IF NOT EXISTS idx_referrals_referred ON referrals(referred_id);
CREATE INDEX IF NOT EXISTS idx_spin_credits_user ON spin_credits(user_id);
'''

async def connect():
    os.makedirs(os.path.dirname(settings.db_path) or '.', exist_ok=True)
    db = await aiosqlite.connect(settings.db_path)
    db.row_factory = aiosqlite.Row
    await db.execute("PRAGMA foreign_keys=ON")
    await db.execute("PRAGMA journal_mode=WAL")
    return db

async def init_db():
    db = await connect()
    try:
        await db.executescript(SCHEMA)

        # users
        ucols = {r['name'] for r in await (await db.execute('PRAGMA table_info(users)')).fetchall()}
        for name, decl in {
            "avatar_url": "TEXT NOT NULL DEFAULT ''",
            "ref_code": "TEXT NOT NULL DEFAULT ''",
            "ref_visits": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if name not in ucols:
                await db.execute(f'ALTER TABLE users ADD COLUMN {name} {decl}')

        # clients
        cols = {r['name'] for r in await (await db.execute('PRAGMA table_info(clients)')).fetchall()}
        for name, decl in {
            "telegram_id": "INTEGER",
            "username": "TEXT NOT NULL DEFAULT ''",
            "max_id": "TEXT NOT NULL DEFAULT ''",
            "whatsapp": "TEXT NOT NULL DEFAULT ''",
            "sms_phone": "TEXT NOT NULL DEFAULT ''",
            "tags": "TEXT NOT NULL DEFAULT ''",
            "debt_amount": "INTEGER NOT NULL DEFAULT 0",
            "tg_hint_shown": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if name not in cols:
                await db.execute(f'ALTER TABLE clients ADD COLUMN {name} {decl}')

        # appointments
        acols = {r['name'] for r in await (await db.execute('PRAGMA table_info(appointments)')).fetchall()}
        for name, decl in {
            "paid_amount": "INTEGER NOT NULL DEFAULT 0",
            "paid_method": "TEXT NOT NULL DEFAULT ''",
        }.items():
            if name not in acols:
                await db.execute(f'ALTER TABLE appointments ADD COLUMN {name} {decl}')

        # master_profiles
        mcols = {r['name'] for r in await (await db.execute('PRAGMA table_info(master_profiles)')).fetchall()}
        for name, decl in {
            "tz_offset": "INTEGER NOT NULL DEFAULT 3",
            "work_hours_json": "TEXT NOT NULL DEFAULT '{}'",
            "default_reminder_channel": "TEXT NOT NULL DEFAULT 'telegram'",
            "default_reminder_minutes": "INTEGER NOT NULL DEFAULT 60",
            "profile_saved": "INTEGER NOT NULL DEFAULT 0",
        }.items():
            if name not in mcols:
                await db.execute(f'ALTER TABLE master_profiles ADD COLUMN {name} {decl}')

        # materials
        matcols = {r['name'] for r in await (await db.execute('PRAGMA table_info(materials)')).fetchall()}
        if "min_quantity" not in matcols:
            await db.execute("ALTER TABLE materials ADD COLUMN min_quantity REAL NOT NULL DEFAULT 0")

        # tickets
        tcols = {r['name'] for r in await (await db.execute('PRAGMA table_info(tickets)')).fetchall()}
        if 'reply' not in tcols:
            await db.execute("ALTER TABLE tickets ADD COLUMN reply TEXT DEFAULT ''")
        if 'replied_at' not in tcols:
            await db.execute("ALTER TABLE tickets ADD COLUMN replied_at TEXT")

        await db.commit()
    finally:
        await db.close()
