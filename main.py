import asyncio
import logging
import os
import sys
from contextlib import asynccontextmanager

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
import uvicorn

load_dotenv()

from app.config import settings
from app.db import init_db
from app.bot import build_router
from app.api import build_api
from app.services import backup_loop
from app.notifications import reminder_loop

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)], force=True,
)
log = logging.getLogger("beautyslot")


async def run():
    await init_db()
    bot = (
        Bot(settings.bot_token, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
        if settings.bot_token
        else None
    )
    from aiogram.fsm.storage.memory import MemoryStorage

    dp = Dispatcher(storage=MemoryStorage())
    if bot:
        dp.include_router(build_router())

    api = build_api(bot)
    api.mount("/", StaticFiles(directory="static", html=True), name="static")

    server = uvicorn.Server(
        uvicorn.Config(
            api,
            host="0.0.0.0",
            port=settings.port,
            log_level=settings.log_level.lower(),
        )
    )

    tasks = [asyncio.create_task(server.serve(), name="fastapi")]

    if bot:
        tasks.append(
            asyncio.create_task(
                dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types()),
                name="telegram-polling",
            )
        )
    else:
        log.warning("BOT_TOKEN is empty: web application starts without Telegram bot")

    tasks.append(asyncio.create_task(backup_loop(bot), name="backup-loop"))

    if bot:
        tasks.append(asyncio.create_task(reminder_loop(bot), name="reminder-loop"))

    log.info("BeautySlot started; port=%s", settings.port)

    try:
        await asyncio.gather(*tasks)
    except Exception:
        log.exception("Fatal application error")
        raise
    finally:
        for task in tasks:
            task.cancel()
        if bot:
            await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        log.info("BeautySlot stopped")
    except Exception:
        log.critical("Application terminated", exc_info=True)
        raise
