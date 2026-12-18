import asyncio
import random
import time
import logging
import html
from datetime import datetime

import aiosqlite
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import (
    Message, Update, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from fastapi import FastAPI, Request

from config import BOT_TOKEN, WEBHOOK_PATH, DB_PATH
from database import (
    init_db, get_or_create_user, get_user_by_username, add_coins, spend_coins,
    get_sympathy, set_sympathy, log_date, get_active_marriage
)
from texts import FLIRT_PHRASES, DAILY_EVENTS, DATE_PLACES, DATE_EVENTS, INTERFERENCE_EVENTS

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()
app = FastAPI()

DATE_VOTES = {}

def safe(t: str) -> str:
    return html.escape(t or "")

def fmt_coins(n: int) -> str:
    return f"🪙 <b>{n}</b> монет"

def today_str():
    return datetime.utcnow().strftime("%Y-%m-%d")

async def resolve_target(message: Message):
    if message.reply_to_message:
        return message.reply_to_message.from_user.id, message.reply_to_message.from_user.first_name
    if message.entities:
        for e in message.entities:
            if e.type == "mention":
                uname = message.text[e.offset:e.offset + e.length].lstrip("@")
                found = await get_user_by_username(uname)
                if found:
                    return found[0], uname
                await message.answer(
                    f"Не нашла @{safe(uname)} в базе. Пусть напишет /start или ответь на его сообщение."
                )
                return None, None
    await message.answer("Ответь на сообщение пользователя или укажи @username.")
    return None, None

@dp.message(Command("start"))
async def cmd_start(message: Message):
    await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        "Привет! Я семейный бот для флуда. 💞\n"
        "Доступно: /help, /profile, /flirt, /date, /sympathy, /event\n"
        "Свадьбы, дети и Mini App — на следующих этапах."
    )

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "<b>Команды:</b>\n"
        "/profile — профиль и монеты\n"
        "/flirt — флирт (кулдаун 2 ч)\n"
        "/date — позвать на свидание (1 раз в день)\n"
        "/sympathy — шкала симпатии\n"
        "/event — случайное событие дня"
    )

@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    row = await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        f"👤 <b>{safe(message.from_user.full_name)}</b>\n"
        f"{fmt_coins(row[0])}"
    )

@dp.message(Command("flirt"))
async def cmd_flirt(message: Message):
    target_id, target_name = await resolve_target(message)
    if not target_id:
        return
    if target_id == message.from_user.id:
        await message.answer("Нельзя флиртовать с самим собой.")
        return

    a, b = sorted((message.from_user.id, target_id))
    now = int(time.time())
    row = await get_sympathy(message.chat.id, a, b)

    if row and now - row[1] < 7200:
        wait = 7200 - (now - row[1])
        await message.answer(f"Рано! Флирт снова доступен через <b>{wait // 60}</b> мин.")
        return

    delta = random.randint(1, 4)
    score = (row[0] if row else 15) + delta
    score = min(300, score)

    await set_sympathy(message.chat.id, a, b, score)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "UPDATE sympathy SET last_flirt_ts=? WHERE chat_id=? AND user_a=? AND user_b=?",
            (now, message.chat.id, a, b)
        )
        await db.commit()

    phrase = random.choice(FLIRT_PHRASES).format(
        user=safe(message.from_user.first_name),
        partner=safe(target_name)
    )
    await message.answer(f"{phrase}\n💗 Симпатия: <b>{score}/300</b> (+{delta})")

@dp.message(Command("sympathy"))
async def cmd_sympathy(message: Message):
    target_id, target_name = await resolve_target(message)
    if not target_id:
        return
    row = await get_sympathy(message.chat.id, message.from_user.id, target_id)
    score = row[0] if row else 15
    await message.answer(
        f"💗 Симпатия между <b>{safe(message.from_user.first_name)}</b> и <b>{safe(target_name)}</b>: "
        f"<b>{score}/300</b>"
    )

@dp.message(Command("date"))
async def cmd_date(message: Message):
    target_id, target_name = await resolve_target(message)
    if not target_id:
        return
    if target_id == message.from_user.id:
        await message.answer("Свидание с самим собой — это грустно. Найди кого-то ещё.")
        return

    await get_or_create_user(message.from_user.id, message.from_user.username)
    a, b = sorted((message.from_user.id, target_id))
    now = int(time.time())
    row = await get_sympathy(message.chat.id, a, b)

    if row and row[3] and now < row[3]:
        wait = row[3] - now
        await message.answer(f"Тебе пока отказали. Попробуй снова через <b>{wait // 60}</b> мин.")
        return
    if row and row[2] and now - row[2] < 86400:
        wait = 86400 - (now - row[2])
        await message.answer(f"Вы уже ходили на свидание сегодня. Следующее через <b>{wait // 3600}</b> ч.")
        return

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Принять 💖", callback_data=f"dacc|{message.chat.id}|{message.from_user.id}|{target_id}"),
        InlineKeyboardButton(text="Отказаться 💔", callback_data=f"ddec|{message.chat.id}|{message.from_user.id}|{target_id}"),
    ]])
    await message.answer(
        f"💌 <b>{safe(message.from_user.first_name)}</b> приглашает <b>{safe(target_name)}</b> на свидание!\n"
        f"<i>Согласишься?</i>",
        reply_markup=kb
    )

@dp.callback_query(lambda c: c.data and (c.data.startswith("dacc|") or c.data.startswith("ddec|")))
async def cb_date_answer(call: CallbackQuery):
    parts = call.data.split("|")
    action, chat_id, initiator_id, target_id = parts[0], int(parts[1]), int(parts[2]), int(parts[3])
    now = int(time.time())

    if call.from_user.id != target_id:
        await call.answer("Это приглашение не для тебя 😉", show_alert=True)
        return

    a, b = sorted((initiator_id, target_id))
    row = await get_sympathy(chat_id, a, b)
    base_score = row[0] if row else 15

    if action == "ddec":
        await set_sympathy(chat_id, a, b, base_score, reject_until=now + 1800)
        await call.message.edit_text(
            f"💔 <b>{safe(call.from_user.first_name)}</b> отказал(а) в свидании. "
            f"<b>{safe(call.message.reply_to_message.from_user.first_name if call.message.reply_to_message else 'Инициатор')}</b>, держись!"
        )
        await call.answer("Отказ принят")
        return

    if row and row[2] and now - row[2] < 86400:
        await call.answer("Вы уже были на свидании сегодня!", show_alert=True)
        return

    buttons = []
    for code, info in DATE_PLACES.items():
        if info["min_symp"] > base_score:
            continue
        buttons.append([InlineKeyboardButton(
            text=f"{info['title']} — {info['cost']}🪙 (+{info['base']}💗)",
            callback_data=f"dloc|{chat_id}|{initiator_id}|{target_id}|{code}"
        )])
    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    await call.message.edit_text(
        f"💖 <b>{safe(call.from_user.first_name)}</b> согласился(ась)!\n"
        f"<b>{safe(call.message.reply_to_message.from_user.first_name if call.message.reply_to_message else 'Инициатор')}</b>, выбирай место свидания:",
        reply_markup=kb
    )
    await call.answer("Ура!")

@dp.callback_query(lambda c: c.data and c.data.startswith("dloc|"))
async def cb_date_location(call: CallbackQuery):
    parts = call.data.split("|")
    chat_id, initiator_id, target_id, place_code = int(parts[1]), int(parts[2]), int(parts[3]), parts[4]

    if call.from_user.id != initiator_id:
        await call.answer("Место выбирает тот, кто пригласил 😉", show_alert=True)
        return

    info = DATE_PLACES.get(place_code)
    if not info:
        await call.answer("Неизвестное место")
        return

    a, b = sorted((initiator_id, target_id))
    now = int(time.time())
    row = await get_sympathy(chat_id, a, b)
    base_score = row[0] if row else 15

    if base_score < info["min_symp"]:
        await call.answer("Симпатия ещё слишком низкая для этого места!", show_alert=True)
        return
    if row and row[2] and now - row[2] < 86400:
        await call.answer("Вы уже были на свидании сегодня!", show_alert=True)
        return

    ok = await spend_coins(initiator_id, info["cost"])
    if not ok:
        await call.answer(f"Не хватает монет! Нужно {info['cost']}🪙", show_alert=True)
        return

    # случайное событие: 60% pos, 25% neutral, 15% fail
    roll = random.random()
    if roll < 0.60:
        pool = DATE_EVENTS["pos"]
    elif roll < 0.85:
        pool = DATE_EVENTS["neutral"]
    else:
        pool = DATE_EVENTS["fail"]

    template, dsym, dcoins = random.choice(pool)
    text = template.format(u=safe(call.from_user.first_name), p=safe(str(target_id)))

    new_score = min(300, max(0, base_score + info["base"] + dsym))
    if dcoins != 0:
        await add_coins(initiator_id, dcoins)

    await set_sympathy(chat_id, a, b, new_score, last_date_ts=now)
    date_id = await log_date(chat_id, a, b, place_code, text, info["base"] + dsym)

    # Проверка "палева" измены (если есть активный брак с кем-то другим в этом чате)
    marriage = await get_active_marriage(chat_id, initiator_id)
    cheat_msg = ""
    if marriage:
        spouse_id = marriage[1] if marriage[0] == initiator_id else marriage[0]
        if spouse_id != target_id and random.random() < 0.30:
            # минус 25 симпатии супругам
            m_a, m_b = sorted((initiator_id, spouse_id))
            m_row = await get_sympathy(chat_id, m_a, m_b)
            m_score = max(0, (m_row[0] if m_row else 15) - 25)
            await set_sympathy(chat_id, m_a, m_b, m_score)
            cheat_msg = f"\n\n👀 <i>Кажется, {safe(call.from_user.first_name)} забыл(а), что в браке... Кто-то видел лишнее! Симпатия супругов −25.</i>"

    await call.message.edit_text(
        f"{info['title']}\n"
        f"💌 {text}\n"
        f"💗 Симпатия: <b>{new_score}/300</b> ({info['base'] + dsym:+d}){cheat_msg}\n\n"
        f"🎲 Гости, помешаем свиданию? Голосуйте!",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🙈 Помешать!", callback_data=f"dint|{date_id}|yes"),
            InlineKeyboardButton(text="😇 Не мешать", callback_data=f"dint|{date_id}|no"),
        ]])
    )
    DATE_VOTES[date_id] = {
        "chat_id": chat_id, "message_id": call.message.message_id,
        "yes": 0, "no": 0, "voters": set(),
        "u_name": call.from_user.first_name,
        "target_name": str(target_id),
        "score": new_score, "a": a, "b": b
    }
    asyncio.create_task(resolve_date_vote(date_id, call.message))
    await call.answer("Свидание началось!")

@dp.callback_query(lambda c: c.data and c.data.startswith("dint|"))
async def cb_date_interfere(call: CallbackQuery):
    parts = call.data.split("|")
    date_id, vote = int(parts[1]), parts[2]
    data = DATE_VOTES.get(date_id)
    if not data:
        await call.answer("Голосование уже завершено.")
        return
    if call.from_user.id in data["voters"]:
        await call.answer("Ты уже голосовал(а)!")
        return
    data["voters"].add(call.from_user.id)
    if vote == "yes":
        data["yes"] += 1
    else:
        data["no"] += 1
    await call.answer("Голос учтён!")

async def resolve_date_vote(date_id: int, message: Message):
    await asyncio.sleep(30)
    data = DATE_VOTES.pop(date_id, None)
    if not data:
        return
    interfere = data["yes"] > data["no"] and data["yes"] >= 1
    result_line = f"Голоса: 🙈 Помешать — <b>{data['yes']}</b>, 😇 Не мешать — <b>{data['no']}</b>."

    extra = ""
    new_score = data["score"]
    if interfere:
        tmpl, dsym, dcoins = random.choice(INTERFERENCE_EVENTS)
        extra = "\n" + tmpl.format(u=safe(data["u_name"]), p=safe(data["target_name"]))
        new_score = min(300, max(0, new_score + dsym))
        await set_sympathy(data["chat_id"], data["a"], data["b"], new_score)
        extra += f"\n💗 Итоговая симпатия: <b>{new_score}/300</b>"

    try:
        await message.edit_reply_markup(reply_markup=None)
        await message.reply(f"🎲 {result_line}{extra}")
    except Exception:
        pass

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
            await db.execute("UPDATE users SET work_blocked_date=? WHERE user_id=?", (today_str(), message.from_user.id))
        await db.execute("UPDATE users SET last_event_ts=? WHERE user_id=?", (now, message.from_user.id))
        await db.commit()

    msg = text.format(
        user=safe(message.from_user.first_name),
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