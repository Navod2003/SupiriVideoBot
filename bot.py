
import os
import time
import hmac
import hashlib
import asyncio
import requests

from urllib.parse import quote
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Header, HTTPException
from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    MessageHandler,
    ContextTypes,
    filters
)

BOT_TOKEN = os.getenv("BOT_TOKEN")
LOOTLABS_API_KEY = os.getenv("LOOTLABS_API_KEY")
ADMIN_ID = 891550474

PUBLIC_URL = os.getenv("PUBLIC_URL", "").rstrip("/")
POSTBACK_SECRET = os.getenv("POSTBACK_SECRET")
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET")

latest_video = None
processed_ids = set()

tg_app = (
    Application.builder()
    .token(BOT_TOKEN)
    .updater(None)
    .build()
)


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Welcome to SupiriVideoBot! 🎬\n\n"
        "Use /get to unlock the latest video."
    )


async def receive_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    global latest_video

    if update.effective_user.id != ADMIN_ID:
        await update.message.reply_text("Not authorized.")
        return

    if update.message.video:
        latest_video = update.message.video.file_id
        await update.message.reply_text("Video saved! ✅")


async def get_video(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not latest_video:
        await update.message.reply_text("No video available yet.")
        return

    chat_id = update.effective_chat.id
    timestamp = int(time.time())
    message = f"{chat_id}.{timestamp}"

    signature = hmac.new(
        POSTBACK_SECRET.encode(),
        message.encode(),
        hashlib.sha256
    ).hexdigest()[:32]

    puid = f"{message}.{signature}"

    data = {
        "title": "SupiriVideo",
        "url": "https://t.me/Supirivideobot?start=unlocked",
        "tier_id": 1,
        "number_of_tasks": 1,
        "theme": 1
    }

    headers = {
        "Authorization": f"Bearer {LOOTLABS_API_KEY}"
    }

    try:
        response = await asyncio.to_thread(
            requests.post,
            "https://creators.lootlabs.gg/api/public/content_locker",
            headers=headers,
            json=data,
            timeout=30
        )

        result = response.json()

        if result.get("type") != "created":
            await update.message.reply_text(
                "Unable to create unlock link. Try again later."
            )
            return

        details = result["message"]
        if isinstance(details, list):
            details = details[0]

        loot_url = details["loot_url"]
        loot_url += "&puid=" + quote(puid, safe="")

        await update.message.reply_text(
            "Complete the LootLabs task to unlock your video:\n\n"
            + loot_url
        )

    except Exception:
        await update.message.reply_text(
            "Something went wrong. Please try again."
        )


@asynccontextmanager
async def lifespan(api: FastAPI):
    if not all([
        BOT_TOKEN,
        LOOTLABS_API_KEY,
        POSTBACK_SECRET,
        WEBHOOK_SECRET,
        PUBLIC_URL
    ]):
        raise RuntimeError("Missing environment variables.")

    await tg_app.initialize()
    await tg_app.start()

    await tg_app.bot.set_webhook(
        url=f"{PUBLIC_URL}/telegram",
        secret_token=WEBHOOK_SECRET
    )

    yield

    await tg_app.bot.delete_webhook()
    await tg_app.stop()
    await tg_app.shutdown()


api = FastAPI(lifespan=lifespan)

tg_app.add_handler(CommandHandler("start", start))
tg_app.add_handler(CommandHandler("get", get_video))
tg_app.add_handler(MessageHandler(filters.VIDEO, receive_video))


@api.get("/")
async def home():
    return {"status": "SupiriVideoBot is running"}


@api.post("/telegram")
async def telegram_webhook(
    request: Request,
    x_telegram_bot_api_secret_token: str = Header(default="")
):
    if not hmac.compare_digest(
        x_telegram_bot_api_secret_token,
        WEBHOOK_SECRET
    ):
        raise HTTPException(status_code=403)

    update = Update.de_json(await request.json(), tg_app.bot)
    await tg_app.update_queue.put(update)

    return {"ok": True}


@api.get("/lootlabs")
async def lootlabs_postback(
    click_id: str,
    unique_id: str,
    ip: str = ""
):
    global latest_video

    try:
        chat_id, timestamp, signature = click_id.split(".")

        message = f"{chat_id}.{timestamp}"

        expected = hmac.new(
            POSTBACK_SECRET.encode(),
            message.encode(),
            hashlib.sha256
        ).hexdigest()[:32]

        if not hmac.compare_digest(signature, expected):
            raise HTTPException(status_code=403)

        if abs(time.time() - int(timestamp)) > 86400:
            raise HTTPException(status_code=403)

        if unique_id in processed_ids:
            return {"status": "already processed"}

        if not latest_video:
            raise HTTPException(status_code=503)

        await tg_app.bot.send_video(
            chat_id=int(chat_id),
            video=latest_video,
            caption="Your video is unlocked! 🎬"
        )

        processed_ids.add(unique_id)

        return {"status": "video sent"}

    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400)
