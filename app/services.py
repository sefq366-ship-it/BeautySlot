from contextlib import asynccontextmanager
import asyncio, logging, os, shutil, sqlite3
from datetime import datetime
from app.config import settings
from app.db import connect


@asynccontextmanager
async def db_connection():
    db = await connect()
    try:
        yield db
    finally:
        await db.close()

log = logging.getLogger("beautyslot.services")

async def backup_once():
    os.makedirs(settings.backup_dir, exist_ok=True)
    if not os.path.exists(settings.db_path):
        return
    stamp = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    target = os.path.join(settings.backup_dir, f"beautyslot_{stamp}.db")
    def copy_db():
        src = sqlite3.connect(settings.db_path)
        dst = sqlite3.connect(target)
        try: src.backup(dst)
        finally: dst.close(); src.close()
    await asyncio.to_thread(copy_db)
    log.info("Database backup created: %s", os.path.basename(target))
    files = sorted([os.path.join(settings.backup_dir, f) for f in os.listdir(settings.backup_dir) if f.endswith('.db')])
    for old in files[:-20]:
        try: os.remove(old)
        except OSError: log.exception("Could not remove old backup")

async def backup_loop():
    while True:
        try:
            await backup_once()
        except Exception:
            log.exception("Scheduled backup failed")
        await asyncio.sleep(6 * 60 * 60)

async def extend_subscription(owner_id: int, months: int):
    async with db_connection() as db:
        await db.execute("UPDATE users SET subscription_until=CASE WHEN subscription_until IS NOT NULL AND subscription_until>datetime('now') THEN datetime(subscription_until, ?) ELSE datetime('now', ?) END WHERE id=?", (f"+{months} months", f"+{months} months", owner_id))
        await db.commit()
