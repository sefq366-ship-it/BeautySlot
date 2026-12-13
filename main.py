import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import uvicorn

from app.api import router as api_router
from app.bot import configure_bot_commands, create_dispatcher
from app.config import settings
from app.db import init_db
from app.services import run_backup_and_send_to_main_admin


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()

    bot = Bot(token=settings.BOT_TOKEN) if settings.BOT_TOKEN else None
    dp = create_dispatcher()
    app.state.bot = bot

    scheduler = AsyncIOScheduler()
    if bot:
        scheduler.add_job(
            run_backup_and_send_to_main_admin,
            "interval",
            hours=settings.BACKUP_INTERVAL_HOURS,
            args=[bot, f"Автоматический бэкап каждые {settings.BACKUP_INTERVAL_HOURS} ч."],
            id="db_backup_job",
            replace_existing=True,
        )
        scheduler.start()

    polling_task = None
    if bot:
        await configure_bot_commands(bot)
        await bot.delete_webhook(drop_pending_updates=True)
        polling_task = asyncio.create_task(dp.start_polling(bot))

    try:
        yield
    finally:
        if scheduler.running:
            scheduler.shutdown(wait=False)
        if polling_task:
            polling_task.cancel()
            try:
                await polling_task
            except asyncio.CancelledError:
                pass
        if bot:
            await bot.session.close()


app = FastAPI(title="BEAUTYSLOT MVP", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)
app.mount("/static", StaticFiles(directory="static"), name="static")


@app.get("/")
async def serve_index():
    return FileResponse("static/index.html")


@app.get("/privacy")
async def serve_privacy():
    return FileResponse("static/privacy.html")


@app.get("/terms")
async def serve_terms():
    return FileResponse("static/terms.html")


if __name__ == "__main__":
    uvicorn.run("main:app", host=settings.HOST, port=settings.PORT, reload=False)
