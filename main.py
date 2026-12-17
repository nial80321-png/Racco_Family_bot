import asyncio
import random
import time
import logging
from datetime import datetime

import aiosqlite
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message, Update
from fastapi import FastAPI, Request

from config import BOT_TOKEN, WEBHOOK_PATH, DB_PATH
from database import init_db, get_or_create_user, add_coins
from texts import FLIRT_PHRASES, DAILY_EVENTS

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()
app = FastAPI()

def pair_key(chat_id: int, u1: int, u2: int):
    a, b = sorted((u1, u2))
    return chat_id, a, b

def today_str():
    return datetime.utcnow().strftime("%Y-%m-%d")

def fmt_coins(n: int) -> str:
    return f"🪙 <b>{n}</b> монет"

@dp.message(Command("start"))
async def cmd_start(message: Message):
    await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        "Привет! Я семейный бот для флуда. 💞\n"
        "Пока доступны: /help, /profile, /flirt, /sympathy, /event\n"
        "Свадьбы, дети и Mini App — на следующих этапах."
    )

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "<b>Команды:</b>\n"
        "/profile — профиль и монеты\n"
        "/flirt — флирт (ответь на сообщение или /flirt @user)\n"
        "/sympathy — шкала симпатии (ответь на сообщение)\n"
        "/event — случайное событие дня (раз в 24 часа)"
    )

@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    row = await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        f"👤 <b>{message.from_user.full_name}</b>\n"
        f"{fmt_coins(row[0])}"
    )

@dp.message(Command("flirt"))
async def cmd_flirt(message: Message):
    target = message.reply_to_message.from_user if message.reply_to_message else None

    if not target:
        if message.entities:
            for e in message.entities:
                if e.type == "mention":
                    uname = message.text[e.offset:e.offset + e.length].lstrip("@")
                    async with aiosqlite.connect(DB_PATH) as db:
                        cur = await db.execute(
                            "SELECT user_id FROM users WHERE LOWER(username)=LOWER(?)",
                            (uname,)
                        )
                        found = await cur.fetchone()
                    if found:
                        class FakeUser:
                            id = found[0]
                            first_name = uname
                        target = FakeUser()
                    else:
                        await message.answer(
                            f"Не нашла пользователя @{uname} в базе. Пусть он сначала напишет /start, либо ответь на его сообщение."
                        )
                        return
        if not target:
            await message.answer("Ответь на сообщение пользователя или напиши: /flirt @user")
            return

    if target.id == message.from_user.id:
        await message.answer("Нельзя флиртовать с самим собой.")
        return

    chat_id, a, b = pair_key(message.chat.id, message.from_user.id, target.id)
    now = int(time.time())

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT score, last_flirt_ts FROM sympathy WHERE chat_id=? AND user_a=? AND user_b=?",
            (chat_id, a, b)
        )
        row = await cur.fetchone()
        if row and now - row[1] < 7200:
            wait = 7200 - (now - row[1])
            await message.answer(f"Рано! Флирт снова доступен через <b>{wait // 60}</b> мин.")
            return

        delta = random.randint(1, 4)
        if row:
            new_score = min(300, row[0] + delta)
            await db.execute(
                "UPDATE sympathy SET score=?, last_flirt_ts=?, last_interaction=? WHERE chat_id=? AND user_a=? AND user_b=?",
                (new_score, now, now, chat_id, a, b)
            )
        else:
            new_score = 15 + delta
            await db.execute(
                "INSERT INTO sympathy (chat_id, user_a, user_b, score, last_interaction, last_flirt_ts) VALUES (?, ?, ?, ?, ?, ?)",
                (chat_id, a, b, new_score, now, now)
            )
        await db.commit()

    phrase = random.choice(FLIRT_PHRASES).format(
        user=message.from_user.first_name,
        partner=target.first_name
    )
    await message.answer(f"{phrase}\n💗 Симпатия: <b>{new_score}/300</b> (+{delta})")

@dp.message(Command("sympathy"))
async def cmd_sympathy(message: Message):
    if not message.reply_to_message:
        await message.answer("Ответь на сообщение пользователя командой /sympathy.")
        return
    target = message.reply_to_message.from_user
    chat_id, a, b = pair_key(message.chat.id, message.from_user.id, target.id)

    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT score FROM sympathy WHERE chat_id=? AND user_a=? AND user_b=?",
            (chat_id, a, b)
        )
        row = await cur.fetchone()
    score = row[0] if row else 15
    await message.answer(
        f"💗 Симпатия между <b>{message.from_user.first_name}</b> и <b>{target.first_name}</b>: "
        f"<b>{score}/300</b>"
    )

@dp.message(Command("event"))
async def cmd_event(message: Message):
    row = await get_or_create_user(message.from_user.id, message.from_user.username)
    now = int(time.time())
    if now - row[2] < 86400:
        wait = 86400 - (now - row[2])
        await message.answer(f"Событие уже было! Следующее через <b>{wait // 3600}</b> ч.")
        return

    ev = random.choice(DAILY_EVENTS)
    text, etype, mn, mx, req_child, block_work = ev
    amount = random.randint(min(mn, mx), max(mn, mx)) if etype == "coins" else random.randint(mn, mx)
    new_coins = row[0]

    if etype == "coins":
        new_coins = await add_coins(message.from_user.id, amount)

    async with aiosqlite.connect(DB_PATH) as db:
        if block_work:
            await db.execute(
                "UPDATE users SET work_blocked_date=? WHERE user_id=?",
                (today_str(), message.from_user.id)
            )
        await db.execute(
            "UPDATE users SET last_event_ts=? WHERE user_id=?",
            (now, message.from_user.id)
        )
        await db.commit()

    msg = text.format(
        user=message.from_user.first_name,
        partner="супруг(а)",
        child="ребёнок",
        amount=abs(amount),
        delta=abs(amount)
    )
    await message.answer(f"🎲 {msg}\n{fmt_coins(new_coins)}")

@app.post(WEBHOOK_PATH)
async def telegram_webhook(request: Request):
    data = await request.json()
    update = Update.model_validate(data, context={"bot": bot})
    await dp.feed_update(bot, update)
    return {"ok": True}

@app.on_event("startup")
async def on_startup():
    await init_db()

@app.get("/")
async def root():
    return {"status": "bot is running"}