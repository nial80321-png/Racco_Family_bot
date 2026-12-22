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
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    Message, Update, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    WebAppInfo
)
from fastapi import FastAPI, Request, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from config import BOT_TOKEN, WEBHOOK_PATH, DB_PATH
from database import (
    init_db, get_or_create_user, get_user_by_username, add_coins, spend_coins,
    get_sympathy, set_sympathy, log_date, get_active_marriage, get_or_create_test_child
)
from texts import (
    FLIRT_PHRASES, DAILY_EVENTS,
    DATE_PLACES, DATE_EVENTS, INTERFERENCE_EVENTS
)

logging.basicConfig(level=logging.INFO)

bot = Bot(
    token=BOT_TOKEN,
    default=DefaultBotProperties(parse_mode=ParseMode.HTML)
)
dp = Dispatcher()
app = FastAPI()

try:
    app.mount("/assets", StaticFiles(directory="assets"), name="assets")
except Exception as e:
    logging.warning(f"assets mount skipped: {e}")

try:
    app.mount("/webapp", StaticFiles(directory="webapp", html=True), name="webapp")
except Exception as e:
    logging.warning(f"webapp mount skipped: {e}")

BOT_USERNAME = "Racco_Family_bot"
WEBAPP_BASE_URL = "https://racco-family-bot.onrender.com/webapp"

USER_NAMES = {}
INVITES = {}
INVITE_SEQ = 0
DATE_VOTES = {}

# ------------------ Вспомогательные функции ------------------

def safe(t: str) -> str:
    return html.escape(t or "")

def fmt_coins(n: int) -> str:
    return f"🪙 <b>{n}</b> монет"

def today_str():
    return datetime.utcnow().strftime("%Y-%m-%d")

def cache_user(first_name: str, user_id: int):
    if first_name:
        USER_NAMES[user_id] = first_name

def get_cached_name(user_id: int, fallback: str = "Игрок") -> str:
    return USER_NAMES.get(user_id, fallback)

def new_invite_id() -> int:
    global INVITE_SEQ
    INVITE_SEQ += 1
    return INVITE_SEQ

def child_startapp_link(chat_id: int) -> str:
    return f"https://t.me/{BOT_USERNAME}?startapp=child_{chat_id}"

async def send_child_button(message: Message, chat_id: int):
    text = (
        "👶 Тестовый ребёнок готов! Открой Mini App, чтобы ухаживать, переодевать и покупать вещи.\n"
        f"<i>Чат: {chat_id}</i>"
    )
    url = f"{WEBAPP_BASE_URL}?chat_id={chat_id}"
    kb_webapp = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👶 Уход за ребёнком", web_app=WebAppInfo(url=url))
    ]])
    try:
        await message.answer(text, reply_markup=kb_webapp)
        return
    except TelegramBadRequest as e:
        logging.warning(f"web_app button rejected: {e}")

    kb_url = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="👶 Уход за ребёнком", url=child_startapp_link(chat_id))
    ]])
    await message.answer(
        text + "\n\n<i>Если кнопка не открывает приложение — включи Main Mini App в BotFather.</i>",
        reply_markup=kb_url
    )

async def resolve_target(message: Message):
    if message.reply_to_message and message.reply_to_message.from_user:
        u = message.reply_to_message.from_user
        cache_user(u.first_name, u.id)
        return u.id, u.first_name

    if message.entities:
        for e in message.entities:
            if e.type == "mention":
                uname = message.text[e.offset:e.offset + e.length].lstrip("@")
                found = await get_user_by_username(uname)
                if found:
                    target_id = found[0]
                    name = USER_NAMES.get(target_id, uname)
                    return target_id, name
                await message.answer(
                    f"Не нашла @{safe(uname)} в базе. Пусть напишет /start или ответь на его сообщение."
                )
                return None, None

    await message.answer("Ответь на сообщение пользователя или укажи @username.")
    return None, None

# ------------------ Команды бота ------------------

@dp.message(Command("start"))
async def cmd_start(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        "Привет! Я семейный бот для флуда. 💞\n"
        "Доступно: /help, /profile, /flirt, /date, /sympathy, /event, /test_child"
    )

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "<b>Команды:</b>\n"
        "/profile — профиль и монеты\n"
        "/flirt — флирт (кулдаун 2 ч)\n"
        "/date — позвать на свидание (1 раз в день)\n"
        "/sympathy — шкала симпатии\n"
        "/event — случайное событие дня\n"
        "/test_child — создать тестового ребёнка и открыть Mini App"
    )

@dp.message(Command("test_child"))
async def cmd_test_child(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    try:
        await get_or_create_user(message.from_user.id, message.from_user.username)
        partner_id = None
        if message.reply_to_message and message.reply_to_message.from_user:
            u = message.reply_to_message.from_user
            if u.id != message.from_user.id and not u.is_bot:
                partner_id = u.id

        child_id, marriage_id = await get_or_create_test_child(
            message.chat.id, message.from_user.id, partner_id
        )
        await send_child_button(message, message.chat.id)
    except Exception as e:
        logging.exception("TEST_CHILD_ERROR")
        await message.answer(f"⚠️ Ошибка создания ребёнка:\n<code>{safe(str(e))}</code>")

@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    row = await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(
        f"👤 <b>{safe(message.from_user.full_name)}</b>\n"
        f"{fmt_coins(row[0])}"
    )

@dp.message(Command("flirt"))
async def cmd_flirt(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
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
    score = min(300, (row[0] if row else 15) + delta)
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
    cache_user(message.from_user.first_name, message.from_user.id)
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

    inv_id = new_invite_id()
    INVITES[inv_id] = {
        "chat_id": message.chat.id,
        "initiator_id": message.from_user.id,
        "initiator_name": message.from_user.first_name,
        "target_id": target_id,
        "target_name": target_name,
        "created_at": now,
    }

    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Принять 💖", callback_data=f"dacc|{inv_id}"),
        InlineKeyboardButton(text="Отказаться 💔", callback_data=f"ddec|{inv_id}"),
    ]])

    await message.answer(
        f"💌 <b>{safe(message.from_user.first_name)}</b> приглашает <b>{safe(target_name)}</b> на свидание!\n"
        f"<i>Согласишься?</i>",
        reply_markup=kb
    )

@dp.callback_query(lambda c: c.data and (c.data.startswith("dacc|") or c.data.startswith("ddec|")))
async def cb_date_answer(call: CallbackQuery):
    cache_user(call.from_user.first_name, call.from_user.id)
    action, inv_id_raw = call.data.split("|", 1)
    inv_id = int(inv_id_raw)
    inv = INVITES.get(inv_id)

    if not inv:
        await call.answer("Приглашение уже неактивно.", show_alert=True)
        return

    chat_id = inv["chat_id"]
    initiator_id = inv["initiator_id"]
    target_id = inv["target_id"]
    initiator_name = inv["initiator_name"]
    target_name = inv["target_name"]

    if call.from_user.id != target_id:
        await call.answer("Это приглашение не для тебя 😉", show_alert=True)
        return

    now = int(time.time())
    a, b = sorted((initiator_id, target_id))
    row = await get_sympathy(chat_id, a, b)
    base_score = row[0] if row else 15

    if action == "ddec":
        await set_sympathy(chat_id, a, b, base_score, reject_until=now + 1800)
        await call.message.edit_text(
            f"💔 <b>{safe(target_name)}</b> отказал(а) в свидании.\n"
            f"<b>{safe(initiator_name)}</b>, держись!"
        )
        await call.answer("Отказ принят")
        return

    if row and row[2] and now - row[2] < 86400:
        await call.answer("Вы уже были на свидании сегодня!", show_alert=True)
        return

    inv["target_name"] = call.from_user.first_name
    buttons = []
    for code, info in DATE_PLACES.items():
        if info["min_symp"] > base_score:
            continue
        buttons.append([InlineKeyboardButton(
            text=f"{info['title']} — {info['cost']}🪙 (+{info['base']}💗)",
            callback_data=f"dloc|{inv_id}|{code}"
        )])

    kb = InlineKeyboardMarkup(inline_keyboard=buttons)

    await call.message.edit_text(
        f"💖 <b>{safe(target_name)}</b> согласился(ась)!\n"
        f"<b>{safe(initiator_name)}</b>, выбирай место свидания:",
        reply_markup=kb
    )
    await call.answer("Ура!")

@dp.callback_query(lambda c: c.data and c.data.startswith("dloc|"))
async def cb_date_location(call: CallbackQuery):
    cache_user(call.from_user.first_name, call.from_user.id)
    parts = call.data.split("|")
    inv_id = int(parts[1])
    place_code = parts[2]
    inv = INVITES.get(inv_id)

    if not inv:
        await call.answer("Приглашение устарело.", show_alert=True)
        return

    chat_id = inv["chat_id"]
    initiator_id = inv["initiator_id"]
    target_id = inv["target_id"]
    initiator_name = call.from_user.first_name
    target_name = inv.get("target_name", get_cached_name(target_id, "партнёр"))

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

    roll = random.random()
    if roll < 0.60:
        pool = DATE_EVENTS["pos"]
    elif roll < 0.85:
        pool = DATE_EVENTS["neutral"]
    else:
        pool = DATE_EVENTS["fail"]

    template, dsym, dcoins = random.choice(pool)
    text = template.format(u=safe(initiator_name), p=safe(target_name))

    new_score = min(300, max(0, base_score + info["base"] + dsym))
    if dcoins != 0:
        await add_coins(initiator_id, dcoins)

    await set_sympathy(chat_id, a, b, new_score, last_date_ts=now)
    date_id = await log_date(chat_id, a, b, place_code, text, info["base"] + dsym)

    marriage = await get_active_marriage(chat_id, initiator_id)
    cheat_msg = ""
    if marriage:
        spouse_id = marriage[2] if marriage[1] == initiator_id else marriage[1]
        if spouse_id != target_id and random.random() < 0.30:
            m_a, m_b = sorted((initiator_id, spouse_id))
            m_row = await get_sympathy(chat_id, m_a, m_b)
            m_score = max(0, (m_row[0] if m_row else 15) - 25)
            await set_sympathy(chat_id, m_a, m_b, m_score)
            cheat_msg = (
                f"\n\n👀 <i>Кажется, {safe(initiator_name)} забыл(а), что в браке... "
                f"Кто-то видел лишнее! Симпатия супругов −25.</i>"
            )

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
        "chat_id": chat_id,
        "message_id": call.message.message_id,
        "yes": 0,
        "no": 0,
        "voters": set(),
        "u_name": initiator_name,
        "target_name": target_name,
        "score": new_score,
        "a": a,
        "b": b,
    }

    asyncio.create_task(resolve_date_vote(date_id, call.message))
    await call.answer("Свидание началось!")

@dp.callback_query(lambda c: c.data and c.data.startswith("dint|"))
async def cb_date_interfere(call: CallbackQuery):
    parts = call.data.split("|")
    date_id = int(parts[1])
    vote = parts[2]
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
    result_line = (
        f"Голоса: 🙈 Помешать — <b>{data['yes']}</b>, "
        f"😇 Не мешать — <b>{data['no']}</b>."
    )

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
    cache_user(message.from_user.first_name, message.from_user.id)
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
        user=safe(message.from_user.first_name),
        partner="супруг(а)",
        child="ребёнок",
        amount=abs(amount),
        delta=abs(amount)
    )
    await message.answer(f"🎲 {msg}\n{fmt_coins(new_coins)}")

# ------------------ API для Mini App (ребёнок) ------------------

async def get_parent_and_child(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, user_a, user_b, shared_budget FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)",
            (chat_id, user_id, user_id)
        )
        marriage = await cur.fetchone()
        if not marriage:
            return None, None
        cur = await db.execute(
            "SELECT * FROM children WHERE marriage_id=? AND taken_by_service=0 ORDER BY id DESC LIMIT 1",
            (marriage["id"],)
        )
        child = await cur.fetchone()
        return dict(marriage), dict(child) if child else None

async def apply_decay_and_get_child(chat_id: int, user_id: int):
    marriage, child = await get_parent_and_child(chat_id, user_id)
    if not child:
        return None, None

    now = int(time.time())
    last_upd = child["last_stats_update"] or now
    elapsed_h = max(0.0, (now - last_upd) / 3600.0)

    hunger = float(child["hunger"])
    energy = float(child["energy"])
    happiness = float(child["happiness"])
    health = float(child["health"])

    if elapsed_h > 0:
        hunger -= 4.0 * elapsed_h
        energy -= 3.0 * elapsed_h
        happiness -= 2.0 * elapsed_h
        if hunger < 20 or energy < 20:
            health -= 5.0 * elapsed_h
        else:
            health -= 1.0 * elapsed_h

        hunger = max(0, min(100, round(hunger)))
        energy = max(0, min(100, round(energy)))
        happiness = max(0, min(100, round(happiness)))
        health = max(0, min(100, round(health)))

        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "UPDATE children SET hunger=?, energy=?, happiness=?, health=?, last_stats_update=? WHERE id=?",
                (hunger, energy, happiness, health, now, child["id"])
            )
            await db.commit()

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM children WHERE id=?", (child["id"],))
        child = dict(await cur.fetchone())
        cur = await db.execute("SELECT item_type, item_id FROM child_unlocks WHERE child_id=?", (child["id"],))
        unlocks = [(r["item_type"], r["item_id"]) for r in await cur.fetchall()]

    return marriage, (child, unlocks)

@app.get("/api/child")
async def api_child(chat_id: int = Query(...), user_id: int = Query(...)):
    marriage, res = await apply_decay_and_get_child(chat_id, user_id)
    if not marriage or not res:
        return JSONResponse({"ok": False, "error": "no_child"}, status_code=404)

    child, unlocks = res
    now = int(time.time())

    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row_u = await cur.fetchone()
        coins_user = row_u["coins"] if row_u else 0

        spouse_id = marriage["user_b"] if marriage["user_a"] == user_id else marriage["user_a"]
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (spouse_id,))
        row_s = await cur.fetchone()
        coins_spouse = row_s["coins"] if row_s else 0

    unlocked_clothes = ["0"]
    unlocked_hats = []
    for t, i in unlocks:
        if t == "clothes":
            unlocked_clothes.append(str(i))
        elif t == "hat":
            unlocked_hats.append(str(i))

    is_sad = (
        child["hunger"] < 25 or child["energy"] < 25 or
        child["happiness"] < 25 or child["health"] < 25
    )

    return {
        "ok": True,
        "child": {
            "id": child["id"],
            "name": child["name"],
            "age_days": child["age_days"],
            "hunger": child["hunger"],
            "energy": child["energy"],
            "happiness": child["happiness"],
            "health": child["health"],
            "skin": str(child["skin"]),
            "hair": str(child["hair"]),
            "clothes": str(child["clothes"] or "0"),
            "hat": str(child["hat"] or ""),
            "hair_color": child["hair_color"] or "#5a3e28",
            "hair_light": child["hair_light"] if child["hair_light"] is not None else 45,
            "eye_color": child["eye_color"] or "#3c8bd9",
            "eye_light": child["eye_light"] if child["eye_light"] is not None else 50,
            "is_sad": is_sad,
            "cooldowns": {
                "feed": max(0, 10800 - (now - (child["last_feed_ts"] or 0))),
                "sleep": max(0, 10800 - (now - (child["last_sleep_ts"] or 0))),
                "play": max(0, 3600 - (now - (child["last_play_ts"] or 0))),
                "walk": max(0, 7200 - (now - (child["last_walk_ts"] or 0))),
                "doctor": max(0, 21600 - (now - (child["last_doctor_ts"] or 0))),
            }
        },
        "coins_user": coins_user,
        "coins_spouse": coins_spouse,
        "shared_budget": bool(marriage["shared_budget"]),
        "unlocked_clothes": unlocked_clothes,
        "unlocked_hats": unlocked_hats,
    }

async def deduct_family_coins(chat_id: int, user_id: int, amount: int) -> bool:
    if amount <= 0:
        return True
    marriage, _ = await get_parent_and_child(chat_id, user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if row and row["coins"] >= amount:
            await db.execute("UPDATE users SET coins=coins-? WHERE user_id=?", (amount, user_id))
            await db.commit()
            return True

        if marriage and marriage["shared_budget"] == 1:
            spouse_id = marriage["user_b"] if marriage["user_a"] == user_id else marriage["user_a"]
            cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (spouse_id,))
            row_s = await cur.fetchone()
            if row_s and row_s["coins"] >= amount:
                await db.execute("UPDATE users SET coins=coins-? WHERE user_id=?", (amount, spouse_id))
                await db.commit()
                return True
    return False

class CareReq(BaseModel):
    chat_id: int
    user_id: int
    action: str

@app.post("/api/child/care")
async def api_child_care(req: CareReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id)
    if not marriage or not res:
        return JSONResponse({"ok": False, "error": "no_child"}, status_code=404)

    child, _ = res
    now = int(time.time())
    action = req.action

    if action == "feed":
        if now - (child["last_feed_ts"] or 0) < 10800:
            return JSONResponse({"ok": False, "error": "cooldown"}, status_code=400)
        if not await deduct_family_coins(req.chat_id, req.user_id, 30):
            return JSONResponse({"ok": False, "error": "no_coins"}, status_code=400)
        new_hunger = min(100, child["hunger"] + 55)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE children SET hunger=?, last_feed_ts=? WHERE id=?", (new_hunger, now, child["id"]))
            await db.commit()
    elif action == "sleep":
        if now - (child["last_sleep_ts"] or 0) < 10800:
            return JSONResponse({"ok": False, "error": "cooldown"}, status_code=400)
        new_energy = min(100, child["energy"] + 60)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE children SET energy=?, last_sleep_ts=? WHERE id=?", (new_energy, now, child["id"]))
            await db.commit()
    elif action == "play":
        if now - (child["last_play_ts"] or 0) < 3600:
            return JSONResponse({"ok": False, "error": "cooldown"}, status_code=400)
        new_happy = min(100, child["happiness"] + 20)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE children SET happiness=?, last_play_ts=? WHERE id=?", (new_happy, now, child["id"]))
            await db.commit()
    elif action == "walk":
        if now - (child["last_walk_ts"] or 0) < 7200:
            return JSONResponse({"ok": False, "error": "cooldown"}, status_code=400)
        new_health = min(100, child["health"] + 15)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE children SET health=?, last_walk_ts=? WHERE id=?", (new_health, now, child["id"]))
            await db.commit()
    elif action == "doctor":
        if now - (child["last_doctor_ts"] or 0) < 21600:
            return JSONResponse({"ok": False, "error": "cooldown"}, status_code=400)
        if not await deduct_family_coins(req.chat_id, req.user_id, 120):
            return JSONResponse({"ok": False, "error": "no_coins"}, status_code=400)
        new_health = min(100, child["health"] + 40)
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE children SET health=?, last_doctor_ts=? WHERE id=?", (new_health, now, child["id"]))
            await db.commit()
    else:
        return JSONResponse({"ok": False, "error": "unknown_action"}, status_code=400)

    return {"ok": True}

class CustomizeReq(BaseModel):
    chat_id: int
    user_id: int
    skin: str
    hair: str
    clothes: str
    hat: str
    hair_color: str
    hair_light: int
    eye_color: str
    eye_light: int

@app.post("/api/child/customize")
async def api_child_customize(req: CustomizeReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id)
    if not marriage or not res:
        return JSONResponse({"ok": False, "error": "no_child"}, status_code=404)

    child, unlocks = res
    unlocked_clothes = {"0"}
    unlocked_hats = set()
    for t, i in unlocks:
        if t == "clothes":
            unlocked_clothes.add(str(i))
        elif t == "hat":
            unlocked_hats.add(str(i))

    if str(req.clothes) not in unlocked_clothes:
        return JSONResponse({"ok": False, "error": "clothes_locked"}, status_code=400)
    if str(req.hat) and str(req.hat) not in unlocked_hats:
        return JSONResponse({"ok": False, "error": "hat_locked"}, status_code=400)

    skin = str(req.skin) if str(req.skin) in {"1", "2", "3", "4"} else "2"

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """UPDATE children SET skin=?, hair=?, clothes=?, hat=?,
               hair_color=?, hair_light=?, eye_color=?, eye_light=? WHERE id=?""",
            (skin, str(req.hair), str(req.clothes), str(req.hat),
             req.hair_color, int(req.hair_light), req.eye_color, int(req.eye_light), child["id"])
        )
        await db.commit()

    return {"ok": True}

class BuyReq(BaseModel):
    chat_id: int
    user_id: int
    item_type: str
    item_id: str

@app.post("/api/child/buy")
async def api_child_buy(req: BuyReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id)
    if not marriage or not res:
        return JSONResponse({"ok": False, "error": "no_child"}, status_code=404)

    child, unlocks = res
    item_type = req.item_type
    item_id = str(req.item_id)

    if item_type not in ("clothes", "hat"):
        return JSONResponse({"ok": False, "error": "bad_type"}, status_code=400)
    if item_type == "clothes" and item_id == "0":
        return {"ok": True}

    already = any(t == item_type and str(i) == item_id for t, i in unlocks)
    if already:
        return {"ok": True}

    cost = 10
    if not await deduct_family_coins(req.chat_id, req.user_id, cost):
        return JSONResponse({"ok": False, "error": "no_coins"}, status_code=400)

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO child_unlocks (child_id, item_type, item_id, bought_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (child["id"], item_type, item_id, req.user_id, int(time.time()))
        )
        await db.commit()

    return {"ok": True}

# ------------------ Инфраструктура ------------------

@app.post(WEBHOOK_PATH)
async def telegram_webhook(request: Request):
    try:
        data = await request.json()
        update = Update.model_validate(data, context={"bot": bot})
        await dp.feed_update(bot, update)
    except Exception:
        logging.exception("WEBHOOK_ERROR")
    return {"ok": True}

@app.on_event("startup")
async def on_startup():
    await init_db()

@app.api_route("/", methods=["GET", "HEAD"])
async def root():
    return {"status": "bot is running"}