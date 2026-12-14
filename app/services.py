from contextlib import asynccontextmanager
import asyncio, json, logging, os, sqlite3, tempfile
from datetime import datetime
from app.config import settings
from app.db import connect
from cryptography.fernet import Fernet, InvalidToken


@asynccontextmanager
async def db_connection():
    db = await connect()
    try:
        yield db
    finally:
        await db.close()


log = logging.getLogger("beautyslot.services")


async def backup_once():
    """Create an encrypted SQLite snapshot. Never leave plaintext backups on disk."""
    if not settings.backup_fernet_key:
        log.error("Encrypted backup skipped: BACKUP_FERNET_KEY is not configured")
        return
    try:
        cipher = Fernet(settings.backup_fernet_key.encode())
    except Exception:
        log.exception("Encrypted backup skipped: BACKUP_FERNET_KEY is invalid")
        return
    os.makedirs(settings.backup_dir, exist_ok=True)
    if not os.path.exists(settings.db_path):
        return
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    target = os.path.join(settings.backup_dir, f"beautyslot_{stamp}.db.enc")
    fd, temporary = tempfile.mkstemp(suffix=".db", dir=settings.backup_dir)
    os.close(fd)
    try:
        def snapshot():
            src = sqlite3.connect(settings.db_path)
            dst = sqlite3.connect(temporary)
            try:
                src.backup(dst)
            finally:
                dst.close()
                src.close()
        await asyncio.to_thread(snapshot)
        with open(temporary, "rb") as handle:
            encrypted = cipher.encrypt(handle.read())
        with open(target, "wb") as handle:
            handle.write(encrypted)
        log.info("Encrypted database backup created: %s", os.path.basename(target))
    finally:
        try:
            os.remove(temporary)
        except OSError:
            pass
    files = sorted(
        os.path.join(settings.backup_dir, f)
        for f in os.listdir(settings.backup_dir)
        if f.endswith('.db.enc')
    )
    for old in files[:-20]:
        try:
            os.remove(old)
        except OSError:
            log.exception("Could not remove old backup")


async def backup_loop(bot=None):
    from aiogram.types import FSInputFile
    while True:
        try:
            before = set(os.listdir(settings.backup_dir)) if os.path.isdir(settings.backup_dir) else set()
            await backup_once()
            if bot and os.path.isdir(settings.backup_dir):
                created = sorted(set(os.listdir(settings.backup_dir)) - before)
                for filename in created:
                    if not filename.endswith('.db.enc'):
                        continue
                    path = os.path.join(settings.backup_dir, filename)
                    for admin_id in settings.admin_ids:
                        try:
                            await bot.send_document(
                                admin_id,
                                FSInputFile(path),
                                caption="Зашифрованная резервная копия BeautySlot. Ключ расшифровки хранится отдельно в Environment.",
                            )
                        except Exception:
                            log.exception("Could not deliver encrypted backup to admin_id=%s", admin_id)
        except Exception:
            log.exception("Scheduled backup failed")
        await asyncio.sleep(6 * 60 * 60)


async def extend_subscription(owner_id: int, months: int):
    async with db_connection() as db:
        await db.execute(
            "UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL "
            "AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) "
            "ELSE datetime('now', ?) END WHERE id=?",
            (f"+{months} months", f"+{months} months", owner_id),
        )
        await db.commit()


async def get_prices(db):
    """Тарифы из БД (админ может менять), иначе — из Environment."""
    cur = await db.execute("SELECT value FROM settings WHERE key='prices_json'")
    row = await cur.fetchone()
    if row:
        try:
            data = json.loads(row["value"])
            if data:
                return {str(k): int(v) for k, v in data.items()}
        except Exception:
            pass
    return dict(settings.prices)
