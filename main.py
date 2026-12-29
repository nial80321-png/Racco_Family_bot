import asyncio
import random
import time
import logging
import html
import io
import os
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
    WebAppInfo, BufferedInputFile, FSInputFile
)
from fastapi import FastAPI, Request, Query
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageFont, ImageOps
from pydantic import BaseModel

from config import BOT_TOKEN, WEBHOOK_PATH, DB_PATH
from database import (
    init_db, get_or_create_user, get_user_by_username, add_coins, spend_coins,
    get_sympathy, set_sympathy, log_date, get_active_marriage, get_or_create_test_child
)
from texts import (
    FLIRT_PHRASES, DAILY_EVENTS,
    DATE_PLACES, DATE_EVENTS, INTERFERENCE_EVENTS,
    WEDDING_TIERS, WEDDING_WISHES, BABY_NAMES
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
WED_INVITES = {}
WED_SEQ = 0
GORKO = {}
GORKO_FINALIZED = set()
GENDER_PARTIES = {}

# ------------------ Вспомогательные ------------------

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

def child_startapp_link(chat_id: int) -> str:
    return f"https://t.me/{BOT_USERNAME}?startapp=child_{chat_id}"

def get_font(size: int):
    paths = [
        "assets/fonts/font.ttf",
        "font.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    ]
    for p in paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return ImageFont.load_default()

async def get_avatar_bytes(user_id: int):
    try:
        photos = await bot.get_user_profile_photos(user_id, limit=1)
        if photos.total_count > 0:
            file_id = photos.photos[0][0].file_id
            tg_file = await bot.get_file(file_id)
            buf = io.BytesIO()
            await bot.download_file(tg_file.file_path, destination=buf)
            return buf.getvalue()
    except Exception as e:
        logging.warning(f"avatar fetch failed for {user_id}: {e}")
    return None

def fit_wish_text(draw, text, max_w=1020, max_h=170):
    for size in range(50, 17, -2):
        font = get_font(size)
        lines = [""]
        for word in text.split():
            test = (lines[-1] + " " + word).strip()
            if draw.textlength(test, font=font) <= max_w or not lines[-1]:
                lines[-1] = test
            else:
                lines.append(word)
        result = "\n".join(lines)
        box = draw.multiline_textbbox((0, 0), result, font=font, align="center")
        if (box[2] - box[0]) <= max_w and (box[3] - box[1]) <= max_h:
            return result, font
    return text, get_font(18)

async def generate_wedding_card(tier: int, u1_id: int, u1_name: str, u2_id: int, u2_name: str):
    info = WEDDING_TIERS.get(tier, WEDDING_TIERS[100])
    template_path = f"assets/zags/{info['file']}"
    if not os.path.exists(template_path):
        return None, None

    card = Image.open(template_path).convert("RGB")
    size = 360
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, size - 1, size - 1), fill=255)

    av1_bytes = await get_avatar_bytes(u1_id) if u1_id else None
    av2_bytes = await get_avatar_bytes(u2_id) if u2_id else None

    for idx, raw in enumerate((av1_bytes, av2_bytes)):
        if raw:
            try:
                ava = Image.open(io.BytesIO(raw)).convert("RGB")
                ava = ImageOps.fit(ava, (size, size), Image.LANCZOS)
                xy = (250, 230) if idx == 0 else (990, 230)
                card.paste(ava, xy, mask)
            except Exception as e:
                logging.warning(f"avatar paste failed: {e}")

    draw = ImageDraw.Draw(card)
    wish_text = random.choice(WEDDING_WISHES)
    wish, wish_font = fit_wish_text(draw, wish_text)
    color = info["text_color"]

    draw.multiline_text((800, 795), wish, font=wish_font, fill=color, anchor="mm", align="center")
    draw.text((800, 970), datetime.utcnow().strftime("%d.%m.%Y"), font=get_font(40), fill=color, anchor="mm")

    buf = io.BytesIO()
    card.save(buf, format="PNG")
    buf.seek(0)
    caption = f"💍 <b>{safe(u1_name)}</b> и <b>{safe(u2_name)}</b> заключили брак!\n{info['title']}"
    return BufferedInputFile(buf.getvalue(), filename="wedding.png"), caption

async def send_with_menu_button(message: Message, text: str, chat_id: int, extra_rows=None):
    kb_rows = [[
        InlineKeyboardButton(text="📱 Меню", web_app=WebAppInfo(url=f"{WEBAPP_BASE_URL}?chat_id={chat_id}"))
    ]]
    if extra_rows:
        kb_rows.extend(extra_rows)
    try:
        await message.answer(text, reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows))
    except TelegramBadRequest:
        kb_rows[0] = [InlineKeyboardButton(text="📱 Меню", url=child_startapp_link(chat_id))]
        await message.answer(
            text + "\n\n<i>Если кнопка не открывает приложение — включи Main Mini App в BotFather.</i>",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows)
        )

# ------------------ Общий бюджет / проверки ------------------

async def get_marriage_full(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)",
            (chat_id, user_id, user_id)
        )
        row = await cur.fetchone()
        return dict(row) if row else None

async def spend_family_coins(chat_id: int, user_id: int, amount: int) -> bool:
    if amount <= 0:
        return True
    marriage = await get_marriage_full(chat_id, user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if marriage and marriage["shared_budget"] == 1:
            if marriage["shared_coins"] >= amount:
                await db.execute("UPDATE marriages SET shared_coins = shared_coins - ? WHERE id=?", (amount, marriage["id"]))
                await db.commit()
                return True
            return False
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if row and row["coins"] >= amount:
            await db.execute("UPDATE users SET coins = coins - ? WHERE user_id=?", (amount, user_id))
            await db.commit()
            return True
    return False

async def check_cooldown(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT until_ts FROM divorce_cooldowns WHERE chat_id=? AND user_id=?", (chat_id, user_id))
        row = await cur.fetchone()
    if row and row[0] > int(time.time()):
        return row[0] - int(time.time())
    return 0

async def check_sympathy_300(chat_id: int, u1: int, u2: int, score: int):
    if score < 300:
        return
    a, b = sorted((u1, u2))
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT id, shared_budget FROM marriages WHERE chat_id=? AND active=1 AND ((user_a=? AND user_b=?) OR (user_a=? AND user_b=?))",
            (chat_id, a, b, b, a)
        )
        mar = await cur.fetchone()
        if not mar:
            return
        cur = await db.execute("SELECT reward_300_claimed FROM marriages WHERE id=?", (mar["id"],))
        m = await cur.fetchone()
        if m and m["reward_300_claimed"] == 1:
            return
        await db.execute("UPDATE marriages SET reward_300_claimed=1 WHERE id=?", (mar["id"],))
        if mar["shared_budget"] == 1:
            await db.execute("UPDATE marriages SET shared_coins = shared_coins + 1000 WHERE id=?", (mar["id"],))
        else:
            await db.execute("UPDATE users SET coins = coins + 500 WHERE user_id IN (?, ?)", (a, b))
        await db.commit()
    try:
        await bot.send_message(chat_id, "💖 <b>Любовь не знает границ!</b>\nВаша симпатия достигла 300! Награда: <b>1000 монет</b> (один раз на пару).")
    except Exception:
        pass

# ------------------ Старт / справка ------------------

@dp.message(Command("start"))
async def cmd_start(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer("Привет! Я семейный бот для флуда. 💞\nКоманды: /help")

@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "<b>Команды:</b>\n"
        "/profile — профиль и монеты\n"
        "/flirt — флирт (2 ч)\n"
        "/date — свидание (1 раз в день)\n"
        "/sympathy — симпатия\n"
        "/marry — предложение брака (симпатия ≥ 70)\n"
        "/family — состав семьи\n"
        "/divorce — развод\n"
        "/child — попытка завести ребёнка\n"
        "/test — тест на беременность (100🪙)\n"
        "/hospital — точный результат (300🪙)\n"
        "/uzy — УЗИ\n"
        "/courses — курсы для беременных\n"
        "/name [id] Имя — выбрать имя ребёнку\n"
        "/event — случайное событие дня"
    )

@dp.message(Command("profile"))
async def cmd_profile(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    row = await get_or_create_user(message.from_user.id, message.from_user.username)
    await message.answer(f"👤 <b>{safe(message.from_user.full_name)}</b>\n{fmt_coins(row[0])}")

# ------------------ Флирт / свидания ------------------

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
                    return found[0], USER_NAMES.get(found[0], uname)
                await message.answer(f"Не нашла @{safe(uname)}. Пусть напишет /start или ответь на сообщение.")
                return None, None
    await message.answer("Ответь на сообщение пользователя или укажи @username.")
    return None, None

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
        await db.execute("UPDATE sympathy SET last_flirt_ts=? WHERE chat_id=? AND user_a=? AND user_b=?", (now, message.chat.id, a, b))
        await db.commit()
    phrase = random.choice(FLIRT_PHRASES).format(user=safe(message.from_user.first_name), partner=safe(target_name))
    await message.answer(f"{phrase}\n💗 Симпатия: <b>{score}/300</b> (+{delta})")
    await check_sympathy_300(message.chat.id, a, b, score)

@dp.message(Command("sympathy"))
async def cmd_sympathy(message: Message):
    target_id, target_name = await resolve_target(message)
    if not target_id:
        return
    row = await get_sympathy(message.chat.id, message.from_user.id, target_id)
    score = row[0] if row else 15
    await message.answer(f"💗 Симпатия между <b>{safe(message.from_user.first_name)}</b> и <b>{safe(target_name)}</b>: <b>{score}/300</b>")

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
    global INVITE_SEQ
    INVITE_SEQ += 1
    inv_id = INVITE_SEQ
    INVITES[inv_id] = {
        "chat_id": message.chat.id, "initiator_id": message.from_user.id,
        "initiator_name": message.from_user.first_name, "target_id": target_id,
        "target_name": target_name, "created_at": now,
    }
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Принять 💖", callback_data=f"dacc|{inv_id}"),
        InlineKeyboardButton(text="Отказаться 💔", callback_data=f"ddec|{inv_id}"),
    ]])
    await message.answer(f"💌 <b>{safe(message.from_user.first_name)}</b> приглашает <b>{safe(target_name)}</b> на свидание!\n<i>Согласишься?</i>", reply_markup=kb)

@dp.callback_query(lambda c: c.data and (c.data.startswith("dacc|") or c.data.startswith("ddec|")))
async def cb_date_answer(call: CallbackQuery):
    cache_user(call.from_user.first_name, call.from_user.id)
    action, inv_id_raw = call.data.split("|", 1)
    inv = INVITES.get(int(inv_id_raw))
    if not inv:
        await call.answer("Приглашение уже неактивно.", show_alert=True)
        return
    if call.from_user.id != inv["target_id"]:
        await call.answer("Это приглашение не для тебя 😉", show_alert=True)
        return
    now = int(time.time())
    a, b = sorted((inv["initiator_id"], inv["target_id"]))
    row = await get_sympathy(inv["chat_id"], a, b)
    base_score = row[0] if row else 15
    if action == "ddec":
        await set_sympathy(inv["chat_id"], a, b, base_score, reject_until=now + 1800)
        await call.message.edit_text(f"💔 <b>{safe(inv['target_name'])}</b> отказал(а) в свидании.\n<b>{safe(inv['initiator_name'])}</b>, держись!")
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
        buttons.append([InlineKeyboardButton(text=f"{info['title']} — {info['cost']}🪙 (+{info['base']}💗)", callback_data=f"dloc|{inv_id_raw}|{code}")])
    await call.message.edit_text(f"💖 <b>{safe(inv['target_name'])}</b> согласился(ась)!\n<b>{safe(inv['initiator_name'])}</b>, выбирай место свидания:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await call.answer("Ура!")

@dp.callback_query(lambda c: c.data and c.data.startswith("dloc|"))
async def cb_date_location(call: CallbackQuery):
    parts = call.data.split("|")
    inv_id_raw, place_code = parts[1], parts[2]
    inv = INVITES.get(int(inv_id_raw))
    if not inv:
        await call.answer("Приглашение устарело.", show_alert=True)
        return
    if call.from_user.id != inv["initiator_id"]:
        await call.answer("Место выбирает тот, кто пригласил 😉", show_alert=True)
        return
    info = DATE_PLACES.get(place_code)
    if not info:
        await call.answer("Неизвестное место")
        return
    a, b = sorted((inv["initiator_id"], inv["target_id"]))
    now = int(time.time())
    row = await get_sympathy(inv["chat_id"], a, b)
    base_score = row[0] if row else 15
    if base_score < info["min_symp"]:
        await call.answer("Симпатия ещё слишком низкая!", show_alert=True)
        return
    if row and row[2] and now - row[2] < 86400:
        await call.answer("Вы уже были на свидании сегодня!", show_alert=True)
        return
    ok = await spend_family_coins(inv["chat_id"], inv["initiator_id"], info["cost"])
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
    text = template.format(u=safe(inv["initiator_name"]), p=safe(inv["target_name"]))
    new_score = min(300, max(0, base_score + info["base"] + dsym))
    if dcoins != 0:
        await add_coins(inv["initiator_id"], dcoins)
    await set_sympathy(inv["chat_id"], a, b, new_score, last_date_ts=now)
    date_id = await log_date(inv["chat_id"], a, b, place_code, text, info["base"] + dsym)
    marriage = await get_active_marriage(inv["chat_id"], inv["initiator_id"])
    cheat_msg = ""
    if marriage:
        spouse_id = marriage[2] if marriage[1] == inv["initiator_id"] else marriage[1]
        if spouse_id != inv["target_id"] and random.random() < 0.30:
            m_a, m_b = sorted((inv["initiator_id"], spouse_id))
            m_row = await get_sympathy(inv["chat_id"], m_a, m_b)
            m_score = max(0, (m_row[0] if m_row else 15) - 25)
            await set_sympathy(inv["chat_id"], m_a, m_b, m_score)
            cheat_msg = f"\n\n👀 <i>Кажется, {safe(inv['initiator_name'])} забыл(а), что в браке... Симпатия супругов −25.</i>"
    await call.message.edit_text(
        f"{info['title']}\n💌 {text}\n💗 Симпатия: <b>{new_score}/300</b> ({info['base'] + dsym:+d}){cheat_msg}\n\n🎲 Гости, помешаем свиданию? Голосуйте!",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🙈 Помешать!", callback_data=f"dint|{date_id}|yes"),
            InlineKeyboardButton(text="😇 Не мешать", callback_data=f"dint|{date_id}|no"),
        ]])
    )
    DATE_VOTES[date_id] = {
        "chat_id": inv["chat_id"], "message_id": call.message.message_id,
        "yes": 0, "no": 0, "voters": set(), "u_name": inv["initiator_name"],
        "target_name": inv["target_name"], "score": new_score, "a": a, "b": b,
    }
    asyncio.create_task(resolve_date_vote(date_id, call.message))
    await call.answer("Свидание началось!")
    await check_sympathy_300(inv["chat_id"], a, b, new_score)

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

# ------------------ Свадьба ------------------

@dp.message(Command("marry"))
async def cmd_marry(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    await get_or_create_user(message.from_user.id, message.from_user.username)
    target_id, target_name = await resolve_target(message)
    if not target_id:
        return
    if target_id == message.from_user.id:
        await message.answer("Жениться на себе? Смело, но нет.")
        return
    cd1 = await check_cooldown(message.chat.id, message.from_user.id)
    cd2 = await check_cooldown(message.chat.id, target_id)
    if cd1 > 0 or cd2 > 0:
        days = max(cd1, cd2) // 86400 + 1
        await message.answer(f"Ты ещё под впечатлением развода. Новый брак возможен через <b>{days} дн.</b>")
        return
    m1 = await get_active_marriage(message.chat.id, message.from_user.id)
    m2 = await get_active_marriage(message.chat.id, target_id)
    if m1 or m2:
        await message.answer("Один из вас уже в браке в этом чате.")
        return
    row = await get_sympathy(message.chat.id, message.from_user.id, target_id)
    score = row[0] if row else 15
    if score < 70:
        await message.answer(f"Слишком рано: симпатия {score}/70.")
        return
    global WED_SEQ
    WED_SEQ += 1
    wid = WED_SEQ
    WED_INVITES[wid] = {
        "chat_id": message.chat.id, "initiator_id": message.from_user.id,
        "initiator_name": message.from_user.first_name, "target_id": target_id,
        "target_name": target_name,
    }
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Да 💍", callback_data=f"wacc|{wid}"),
        InlineKeyboardButton(text="Нет 💔", callback_data=f"wdec|{wid}"),
    ]])
    await message.answer(f"💍 <b>{safe(message.from_user.first_name)}</b> делает предложение <b>{safe(target_name)}</b>!\nСогласишься?", reply_markup=kb)

@dp.callback_query(lambda c: c.data and (c.data.startswith("wacc|") or c.data.startswith("wdec|")))
async def cb_wed_answer(call: CallbackQuery):
    action, wid_raw = call.data.split("|", 1)
    inv = WED_INVITES.get(int(wid_raw))
    if not inv:
        await call.answer("Предложение неактивно.", show_alert=True)
        return
    if call.from_user.id != inv["target_id"]:
        await call.answer("Это предложение не для тебя 😉", show_alert=True)
        return
    if action == "wdec":
        await call.message.edit_text(f"💔 <b>{safe(inv['target_name'])}</b> отказал(а). <b>{safe(inv['initiator_name'])}</b>, держись!")
        await call.answer("Отказ")
        return
    buttons = []
    for tier, info in WEDDING_TIERS.items():
        buttons.append([InlineKeyboardButton(text=f"{info['title']} — {tier}🪙", callback_data=f"wtier|{wid_raw}|{tier}")])
    await call.message.edit_text(f"💖 <b>{safe(inv['target_name'])}</b> согласился(ась)!\n<b>{safe(inv['initiator_name'])}</b>, выбери формат свадьбы:", reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons))
    await call.answer("Ура!")

@dp.callback_query(lambda c: c.data and c.data.startswith("wtier|"))
async def cb_wed_tier(call: CallbackQuery):
    parts = call.data.split("|")
    wid_raw, tier = parts[1], int(parts[2])
    inv = WED_INVITES.get(int(wid_raw))
    if not inv:
        await call.answer("Предложение устарело.", show_alert=True)
        return
    if call.from_user.id != inv["initiator_id"]:
        await call.answer("Формат выбирает тот, кто сделал предложение 😉", show_alert=True)
        return
    ok = await spend_family_coins(inv["chat_id"], inv["initiator_id"], tier)
    if not ok:
        await call.answer(f"Не хватает {tier} монет!", show_alert=True)
        return
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            """INSERT INTO marriages (chat_id, user_a, user_b, tier, shared_budget, budget_chosen, active, created_at)
               VALUES (?, ?, ?, ?, 0, 0, 1, ?)""",
            (inv["chat_id"], inv["initiator_id"], inv["target_id"], tier, now)
        )
        marriage_id = cur.lastrowid
        await db.commit()
    if tier == 700:
        a, b = sorted((inv["initiator_id"], inv["target_id"]))
        row = await get_sympathy(inv["chat_id"], a, b)
        base = row[0] if row else 15
        new_score = min(300, base + 50)
        await set_sympathy(inv["chat_id"], a, b, new_score)
        await check_sympathy_300(inv["chat_id"], a, b, new_score)
    photo, caption = await generate_wedding_card(tier, inv["initiator_id"], inv["initiator_name"], inv["target_id"], inv["target_name"])
    await call.message.edit_text(f"💍 Свадьба: {WEDDING_TIERS[tier]['title']}")
    if photo:
        await call.message.answer_photo(photo=photo, caption=caption)
    else:
        await call.message.answer(caption or "💍 Брак заключён!")
    if tier == 700:
        a, b = sorted((inv["initiator_id"], inv["target_id"]))
        GORKO[inv["chat_id"]] = {"until": now + 60, "count": 0, "a": a, "b": b, "marriage_id": marriage_id}
        GORKO_FINALIZED.discard(inv["chat_id"])
        asyncio.create_task(finalize_gorko(inv["chat_id"]))
        await call.message.answer("🎉 Гости, у вас 1 минута! Кричите «горько» в чат (максимум 30 сообщений)!")
    kb_budget = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="💰 Общий бюджет", callback_data=f"budg|{marriage_id}|shared"),
        InlineKeyboardButton(text="💳 Раздельный", callback_data=f"budg|{marriage_id}|separate"),
    ]])
    await call.message.answer("Выберите тип семейного бюджета (решение принимают оба супруга):", reply_markup=kb_budget)
    WED_INVITES.pop(int(wid_raw), None)

@dp.callback_query(lambda c: c.data and c.data.startswith("budg|"))
async def cb_budget(call: CallbackQuery):
    parts = call.data.split("|")
    marriage_id, choice = int(parts[1]), parts[2]
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM marriages WHERE id=?", (marriage_id,))
        mar = await cur.fetchone()
        if not mar or mar["budget_chosen"] == 1:
            await call.answer("Выбор бюджета уже сделан.")
            return
        if call.from_user.id not in (mar["user_a"], mar["user_b"]):
            await call.answer("Это только для супругов.")
            return
        await db.execute("INSERT OR REPLACE INTO budget_votes (marriage_id, user_id, choice) VALUES (?, ?, ?)", (marriage_id, call.from_user.id, choice))
        await db.commit()
        cur = await db.execute("SELECT user_id, choice FROM budget_votes WHERE marriage_id=?", (marriage_id,))
        votes = {r["user_id"]: r["choice"] for r in await cur.fetchall()}
        if "separate" in votes.values():
            await db.execute("UPDATE marriages SET shared_budget=0, budget_chosen=1 WHERE id=?", (marriage_id,))
            await db.commit()
            await call.message.edit_text("💳 Семейный бюджет: <b>раздельный</b>.")
            await call.answer("Раздельный бюджет")
            return
        if len(votes) == 2 and all(v == "shared" for v in votes.values()):
            cur = await db.execute("SELECT user_id, coins FROM users WHERE user_id IN (?, ?)", (mar["user_a"], mar["user_b"]))
            rows = await cur.fetchall()
            total = sum(r["coins"] for r in rows)
            await db.execute("UPDATE users SET coins=0 WHERE user_id IN (?, ?)", (mar["user_a"], mar["user_b"]))
            await db.execute("UPDATE marriages SET shared_budget=1, budget_chosen=1, shared_coins=? WHERE id=?", (total, marriage_id))
            await db.commit()
            await call.message.edit_text(f"💰 Семейный бюджет: <b>общий</b> ({total}🪙 в кошельке).")
            await call.answer("Общий бюджет")
        else:
            await call.answer("Ждём второго супруга...")

# ------------------ «Горько!» ------------------

def is_gorko_message(message: Message) -> bool:
    if not message.text or message.text.startswith("/"):
        return False
    session = GORKO.get(message.chat.id)
    if not session:
        return False
    if int(time.time()) > session["until"]:
        return False
    return "горько" in message.text.lower()

@dp.message(is_gorko_message)
async def gorko_listener(message: Message):
    session = GORKO.get(message.chat.id)
    if not session or session["count"] >= 30:
        return
    session["count"] += 1
    a, b = session["a"], session["b"]
    row = await get_sympathy(message.chat.id, a, b)
    base = row[0] if row else 15
    new_score = min(300, base + 1)
    await set_sympathy(message.chat.id, a, b, new_score)
    if session["count"] == 30:
        await message.reply("🎉 30 раз «Горько!» — максимум симпатии получен!")
    await check_sympathy_300(message.chat.id, a, b, new_score)

async def finalize_gorko(chat_id: int):
    await asyncio.sleep(61)
    if chat_id in GORKO_FINALIZED:
        return
    GORKO_FINALIZED.add(chat_id)
    session = GORKO.pop(chat_id, None)
    if not session:
        return
    try:
        await bot.send_message(chat_id, f"🥂 «Горько!» кричали <b>{session['count']}</b> раз. +{session['count']} симпатии!")
    except Exception:
        pass

# ------------------ Семья / имя / развод ------------------

@dp.message(Command("family"))
async def cmd_family(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Ты пока не в браке в этом чате.")
        return
    spouse_id = mar["user_b"] if mar["user_a"] == message.from_user.id else mar["user_a"]
    spouse_name = get_cached_name(spouse_id, "Супруг(а)")
    a, b = sorted((mar["user_a"], mar["user_b"]))
    row = await get_sympathy(message.chat.id, a, b)
    score = row[0] if row else 15
    days = max(1, (int(time.time()) - mar["created_at"]) // 86400 + 1)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM children WHERE marriage_id=? AND taken_by_service=0 ORDER BY id", (mar["id"],))
        kids = [dict(r) for r in await cur.fetchall()]

    budget_line = f"💰 Общий бюджет: <b>{mar['shared_coins']}</b> монет" if mar["shared_budget"] == 1 else "💳 Бюджет раздельный"
    kids_line = "Дети: пока нет"
    extra_rows = []
    if kids:
        lines = []
        for idx, k in enumerate(kids, start=1):
            gtxt = {"boy": "👦", "girl": "👧"}.get(k.get("gender", ""), "👶")
            lines.append(f"• #{idx} (ID {k['id']}) {gtxt} {safe(k['name'])} — {k['age_days']} дн.")
            extra_rows.append([InlineKeyboardButton(text=f"✏️ Переименовать #{idx}", callback_data=f"nmp|{k['id']}")])
        kids_line = "Дети:\n" + "\n".join(lines)

    text = (
        f"👨‍👩‍👧 <b>Семья</b>\n"
        f"💞 {safe(message.from_user.first_name)} + {safe(spouse_name)}\n"
        f"📅 Вместе: <b>{days} дн.</b>\n"
        f"💗 Симпатия: <b>{score}/300</b>\n"
        f"{budget_line}\n"
        f"{kids_line}"
    )
    await send_with_menu_button(message, text, message.chat.id, extra_rows if kids else None)

@dp.message(Command("name"))
async def cmd_name(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала нужен брак и ребёнок.")
        return
    parts = (message.text or "").split()
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM children WHERE marriage_id=? AND taken_by_service=0 ORDER BY id", (mar["id"],))
        kids = [dict(r) for r in await cur.fetchall()]
    if not kids:
        await message.answer("У вас пока нет детей.")
        return
    if len(parts) < 2:
        await message.answer("Напиши: <code>/name Аня</code> или <code>/name &lt;id&gt; Аня</code>")
        return

    target = None
    if len(parts) >= 3 and parts[1].isdigit():
        cid = int(parts[1])
        new_name = " ".join(parts[2:])[:24]
        target = next((k for k in kids if k["id"] == cid), None)
        if not target:
            await message.answer("Ребёнок с таким ID не найден.")
            return
    else:
        new_name = " ".join(parts[1:])[:24]
        if len(kids) > 1:
            lines = []
            for idx, k in enumerate(kids, start=1):
                gtxt = {"boy": "👦", "girl": "👧"}.get(k.get("gender", ""), "👶")
                lines.append(f"#{idx} (ID {k['id']}) {gtxt} {safe(k['name'])}")
            await message.answer("У вас несколько детей. Укажи ID:\n" + "\n".join(lines) + "\nНапример: <code>/name 3 Аня</code>")
            return
        target = kids[0]

    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE children SET name=? WHERE id=?", (new_name, target["id"]))
        await db.commit()
    await message.answer(f"✅ Ребёнок теперь зовётся <b>{safe(new_name)}</b>!")

@dp.callback_query(lambda c: c.data and c.data.startswith("nmp|"))
async def cb_name_prompt(call: CallbackQuery):
    child_id = int(call.data.split("|")[1])
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM children WHERE id=?", (child_id,))
        child = await cur.fetchone()
    if not child:
        await call.answer("Ребёнок не найден.")
        return
    gtxt = {"boy": "👦 мальчик", "girl": "👧 девочка"}.get(child["gender"] or "", "👶")
    await call.answer()
    kb_rows = [
        [InlineKeyboardButton(text=n, callback_data=f"setn|{child_id}|{n}") for n in BABY_NAMES[:3]],
        [InlineKeyboardButton(text=n, callback_data=f"setn|{child_id}|{n}") for n in BABY_NAMES[3:]],
    ]
    await call.message.answer(
        f"Имя для {gtxt} (ID {child_id}, сейчас: {safe(child['name'])}):\n"
        f"Выбери кнопкой или напиши <code>/name {child_id} Имя</code>",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows)
    )

@dp.callback_query(lambda c: c.data and c.data.startswith("setn|"))
async def cb_set_name(call: CallbackQuery):
    parts = call.data.split("|")
    child_id, name = int(parts[1]), parts[2]
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE children SET name=? WHERE id=?", (name, child_id))
        await db.commit()
    await call.answer(f"Имя: {name}")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await call.message.answer(f"✅ Ребёнок (ID {child_id}) теперь зовётся <b>{safe(name)}</b>!")

@dp.message(Command("divorce"))
async def cmd_divorce(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Ты не в браке в этом чате.")
        return
    spouse_id = mar["user_b"] if mar["user_a"] == message.from_user.id else mar["user_a"]
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="Подтвердить развод 💔", callback_data=f"divc|{mar['id']}"),
        InlineKeyboardButton(text="Отказаться", callback_data=f"divn|{mar['id']}"),
    ]])
    await message.answer(f"💔 <b>{safe(message.from_user.first_name)}</b> хочет развестись с <b>{safe(get_cached_name(spouse_id, 'супругом'))}</b>.\nПодтвердишь?", reply_markup=kb)

@dp.callback_query(lambda c: c.data and (c.data.startswith("divc|") or c.data.startswith("divn|")))
async def cb_divorce(call: CallbackQuery):
    action, mid_raw = call.data.split("|", 1)
    marriage_id = int(mid_raw)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM marriages WHERE id=? AND active=1", (marriage_id,))
        mar = await cur.fetchone()
        if not mar:
            await call.answer("Брак уже расторгнут.")
            return
        if call.from_user.id not in (mar["user_a"], mar["user_b"]):
            await call.answer("Это не твой брак.")
            return
        if action == "divn":
            a, b = sorted((mar["user_a"], mar["user_b"]))
            row = await get_sympathy(call.message.chat.id, a, b)
            score = max(0, (row[0] if row else 15) - 5)
            await set_sympathy(call.message.chat.id, a, b, score)
            await call.message.edit_text("Развод отменён. Но осадочек остался... −5 симпатии.")
            await call.answer("Отмена")
            return
        if mar["shared_budget"] == 1 and mar["shared_coins"] > 0:
            half = mar["shared_coins"] // 2
            rem = mar["shared_coins"] - half
            await db.execute("UPDATE users SET coins = coins + ? WHERE user_id=?", (half, mar["user_a"]))
            await db.execute("UPDATE users SET coins = coins + ? WHERE user_id=?", (rem, mar["user_b"]))
        await db.execute("UPDATE marriages SET active=0, shared_coins=0 WHERE id=?", (marriage_id,))
        until = int(time.time()) + 3 * 86400
        await db.execute("INSERT OR REPLACE INTO divorce_cooldowns (chat_id, user_id, until_ts) VALUES (?, ?, ?)", (call.message.chat.id, mar["user_a"], until))
        await db.execute("INSERT OR REPLACE INTO divorce_cooldowns (chat_id, user_id, until_ts) VALUES (?, ?, ?)", (call.message.chat.id, mar["user_b"], until))
        await db.commit()
    await call.message.edit_text("💔 Брак расторгнут. Общий бюджет поделён пополам (если был).\nНовый брак в этом чате возможен через 3 дня.")
    await call.answer("Развод")

# ------------------ Зачатие / беременность / УЗИ / гендер-пати ------------------

def gen_genders(twins: bool) -> str:
    if twins:
        return f"{random.choice(['boy','girl'])},{random.choice(['boy','girl'])}"
    return random.choice(["boy", "girl"])

def genders_text(gender_str: str) -> str:
    if not gender_str:
        return "неизвестно"
    parts = [g.strip() for g in gender_str.split(",") if g.strip()]
    map_g = {"boy": "👦 мальчик", "girl": "👧 девочка"}
    if len(parts) == 1:
        return map_g.get(parts[0], parts[0])
    return " и ".join(map_g.get(g, g) for g in parts)

async def check_birth(marriage_id: int, chat_id: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE marriage_id=? AND born=0 ORDER BY id DESC LIMIT 1", (marriage_id,))
        preg = await cur.fetchone()
        if not preg:
            return None
        if preg["due_at"] > now:
            return preg

        gender_str = preg["gender"] or ""
        if not gender_str:
            gender_str = gen_genders(bool(preg["twins"]))
            await db.execute("UPDATE pregnancies SET gender=? WHERE id=?", (gender_str, preg["id"]))
        genders = [g.strip() for g in gender_str.split(",") if g.strip()]

        await db.execute("UPDATE pregnancies SET born=1 WHERE id=?", (preg["id"],))
        await db.execute("UPDATE marriages SET last_birth_ts=? WHERE id=?", (now, marriage_id))

        count = 2 if preg["twins"] else 1
        created = []
        for idx in range(count):
            g = genders[idx] if idx < len(genders) else random.choice(["boy", "girl"])
            cur = await db.execute(
                """INSERT INTO children
                   (marriage_id, name, gender, stage, age_days, hunger, energy, happiness, health,
                    skin, hair, clothes, hat, hair_color, hair_light, eye_color, eye_light,
                    last_stats_update, born_at)
                   VALUES (?, 'Малыш', ?, 'infant', 1, 80, 80, 80, 80,
                           '2', '01', '0', '', '#5a3e28', 45, '#3c8bd9', 50, ?, ?)""",
                (marriage_id, g, now, now)
            )
            created.append((cur.lastrowid, g))
        await db.commit()

    await bot.send_message(chat_id, "🎉 Пополнение в семье! Родился(ась) малыш" + (" (двойня!)" if count == 2 else "") + "!")
    for idx, (cid, g) in enumerate(created, start=1):
        gtxt = "👦 мальчик" if g == "boy" else "👧 девочка"
        prefix = f"Малыш #{idx} ({gtxt})" if count > 1 else f"Малыш ({gtxt})"
        kb_rows = [
            [InlineKeyboardButton(text=n, callback_data=f"setn|{cid}|{n}") for n in BABY_NAMES[:3]],
            [InlineKeyboardButton(text=n, callback_data=f"setn|{cid}|{n}") for n in BABY_NAMES[3:]],
        ]
        await bot.send_message(
            chat_id,
            f"Выбери имя для {prefix} (ID {cid}) или напиши <code>/name {cid} Имя</code>:",
            reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows)
        )
    return True

@dp.message(Command("child"))
async def cmd_child(message: Message):
    cache_user(message.from_user.first_name, message.from_user.id)
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Завести ребёнка можно только в браке.")
        return
    await check_birth(mar["id"], message.chat.id)
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE marriage_id=? AND born=0 ORDER BY id DESC LIMIT 1", (mar["id"],))
        active = await cur.fetchone()
        if active:
            await message.answer("Вы уже ждёте пополнения! Используй /test, /hospital или /uzy.")
            return
        if now - (mar["last_birth_ts"] or 0) < 10 * 86400:
            wait = 10 * 86400 - (now - (mar["last_birth_ts"] or 0))
            await message.answer(f"После родов нужно подождать ещё <b>{wait // 86400 + 1} дн.</b>")
            return
        if now - (mar["last_conceive_attempt"] or 0) < 86400:
            wait = 86400 - (now - (mar["last_conceive_attempt"] or 0))
            await message.answer(f"Попытка уже была сегодня. Следующая через <b>{wait // 3600}</b> ч.")
            return
        await db.execute("UPDATE marriages SET last_conceive_attempt=? WHERE id=?", (now, mar["id"]))
        await db.commit()
    a, b = sorted((mar["user_a"], mar["user_b"]))
    row = await get_sympathy(message.chat.id, a, b)
    score = row[0] if row else 15
    chance = 0.35 + min(0.10, score / 3000)
    if random.random() < chance:
        twins = 1 if random.random() < 0.05 else 0
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT INTO pregnancies (marriage_id, chat_id, conceived_at, due_at, known, twins, born) VALUES (?, ?, ?, ?, 0, ?, 0)",
                (mar["id"], message.chat.id, now, now + 14 * 86400, twins)
            )
            await db.commit()
    await message.answer("🍷 Вы провели вечер вместе...")

@dp.message(Command("test"))
async def cmd_test(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала нужен брак.")
        return
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE marriage_id=? AND born=0 ORDER BY id DESC LIMIT 1", (mar["id"],))
        preg = await cur.fetchone()
        if not preg:
            await message.answer("Сейчас нет активной беременности.")
            return
        if preg["known"] == 1:
            await message.answer("Ты уже знаешь результат!")
            return
        if preg["test_at"] == 0:
            if not await spend_family_coins(message.chat.id, message.from_user.id, 100):
                await message.answer("Не хватает 100 монет на тест.")
                return
            await db.execute("UPDATE pregnancies SET test_at=? WHERE id=?", (now + 1200, preg["id"]))
            await db.commit()
            await message.answer("🧪 Тест куплен! Результат придёт через 20 минут (напиши /test снова).")
            return
        if now < preg["test_at"]:
            wait = preg["test_at"] - now
            await message.answer(f"⏳ Результат теста будет готов через <b>{wait // 60}</b> мин.")
            return
        await db.execute("UPDATE pregnancies SET known=1 WHERE id=?", (preg["id"],))
        await db.commit()
    await message.answer("🧪 Тест <b>положительный</b>! В семье ожидается пополнение!")

@dp.message(Command("hospital"))
async def cmd_hospital(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала нужен брак.")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE marriage_id=? AND born=0 ORDER BY id DESC LIMIT 1", (mar["id"],))
        preg = await cur.fetchone()
        if not preg:
            await message.answer("Сейчас нет активной беременности.")
            return
        if preg["known"] == 1:
            await message.answer("Обследование уже подтвердило беременность!")
            return
        if not await spend_family_coins(message.chat.id, message.from_user.id, 300):
            await message.answer("Не хватает 300 монет на обследование.")
            return
        await db.execute("UPDATE pregnancies SET known=1 WHERE id=?", (preg["id"],))
        await db.commit()
    extra = " Двойня!" if preg["twins"] else ""
    await message.answer(f"🏥 Обследование подтвердило беременность!{extra} Срок: 14 дней.")

def pick_uzy_image(stage: int, twins: bool):
    kind = "twins" if twins else "single"
    candidates = []
    for i in range(1, 11):
        p = f"assets/uzy/uzy_{stage}_{kind}_{i}.jpg"
        if os.path.exists(p):
            candidates.append(p)
    if not candidates:
        return None
    return random.choice(candidates)

@dp.message(Command("uzy"))
async def cmd_uzy(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала нужен брак.")
        return
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE marriage_id=? AND born=0 ORDER BY id DESC LIMIT 1", (mar["id"],))
        preg = await cur.fetchone()
        if not preg:
            await message.answer("Нет активной беременности.")
            return
        day = (now - preg["conceived_at"]) // 86400 + 1
        if day <= 5:
            stage, cost = 1, 150
        elif day <= 10:
            stage, cost = 2, 200
        else:
            stage, cost = 3, 250
        if not await spend_family_coins(message.chat.id, message.from_user.id, cost):
            await message.answer(f"Не хватает {cost} монет на УЗИ.")
            return

    img_path = pick_uzy_image(stage, bool(preg["twins"]))
    if stage == 1:
        caption = "🩺 Первый скрининг: " + ("двойня! 👶👶" if preg["twins"] else "один малыш 👶")
        if img_path:
            await message.answer_photo(photo=FSInputFile(img_path), caption=caption)
        else:
            await message.answer(caption)
    elif stage == 2:
        caption = ("🩺 Второй скрининг: малыши подросли! Двойня!" if preg["twins"] else "🩺 Второй скрининг: малыш подрос!")
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="🔍 Узнать пол сразу", callback_data=f"uzy_g|{preg['id']}")],
            [InlineKeyboardButton(text="🎀 Гендер-пати 7×7 — 300🪙", callback_data=f"gp_s|{preg['id']}")]
        ])
        if img_path:
            await message.answer_photo(photo=FSInputFile(img_path), caption=caption + "\nКак узнать пол?", reply_markup=kb)
        else:
            await message.answer(caption + "\nКак узнать пол?", reply_markup=kb)
    else:
        caption = ("🩺 Третий скрининг: малыши мило улыбаются. +5 симпатии 💗 (двойня!)" if preg["twins"]
                   else "🩺 Третий скрининг: малыш мило улыбается. +5 симпатии 💗")
        if img_path:
            await message.answer_photo(photo=FSInputFile(img_path), caption=caption)
        else:
            await message.answer(caption)
        a, b = sorted((mar["user_a"], mar["user_b"]))
        row = await get_sympathy(message.chat.id, a, b)
        base = row[0] if row else 15
        new_s = min(300, base + 5)
        await set_sympathy(message.chat.id, a, b, new_s)
        await check_sympathy_300(message.chat.id, a, b, new_s)

@dp.callback_query(lambda c: c.data and c.data.startswith("uzy_g|"))
async def cb_uzy_gender(call: CallbackQuery):
    preg_id = int(call.data.split("|")[1])
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE id=?", (preg_id,))
        preg = await cur.fetchone()
        if not preg:
            await call.answer("Беременность не найдена.", show_alert=True)
            return
        g = preg["gender"] or gen_genders(bool(preg["twins"]))
        await db.execute("UPDATE pregnancies SET gender=?, gender_revealed=1 WHERE id=?", (g, preg_id))
        await db.commit()
    await call.answer("Пол определён!")
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    await call.message.answer(f"🔍 Результат УЗИ: <b>{genders_text(g)}</b>!")

def build_gp_kb(preg_id: int):
    state = GENDER_PARTIES.get(preg_id)
    cells = state["cells"]
    rows = [[
        InlineKeyboardButton(text="💙 За мальчика", callback_data=f"gps|{preg_id}|b"),
        InlineKeyboardButton(text="💗 За девочку", callback_data=f"gps|{preg_id}|p"),
    ]]
    for r in range(7):
        row = []
        for c in range(7):
            idx = r * 7 + c
            val = cells[idx]
            txt = "⬜" if not val else ("💙" if val == "b" else "💗")
            row.append(InlineKeyboardButton(text=txt, callback_data=f"gpc|{preg_id}|{idx}"))
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)

@dp.callback_query(lambda c: c.data and c.data.startswith("gp_s|"))
async def cb_gp_start(call: CallbackQuery):
    preg_id = int(call.data.split("|")[1])
    if preg_id in GENDER_PARTIES:
        await call.answer("Пати уже идёт!", show_alert=True)
        return
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE id=?", (preg_id,))
        preg = await cur.fetchone()
        if not preg:
            await call.answer("Беременность не найдена.", show_alert=True)
            return
        if not await spend_family_coins(call.message.chat.id, call.from_user.id, 300):
            await call.answer("Не хватает 300 монет на гендер-пати!", show_alert=True)
            return
        g = preg["gender"] or gen_genders(bool(preg["twins"]))
        await db.execute("UPDATE pregnancies SET gender=? WHERE id=?", (g, preg_id))
        await db.commit()
    GENDER_PARTIES[preg_id] = {
        "chat_id": call.message.chat.id, "cells": [""] * 49, "colors": {},
        "end_ts": int(time.time()) + 120, "genders": g, "twins": bool(preg["twins"]),
    }
    kb = build_gp_kb(preg_id)
    try:
        await call.message.edit_reply_markup(reply_markup=None)
    except Exception:
        pass
    msg = await call.message.answer(
        "🎀 <b>Гендер-пати!</b>\nВыберите цвет (💙/💗) и нажимайте на пустые клетки. Время: 2 минуты!",
        reply_markup=kb
    )
    GENDER_PARTIES[preg_id]["message_id"] = msg.message_id
    asyncio.create_task(finalize_gender_party(preg_id, msg))
    await call.answer("Пати началась!")

@dp.callback_query(lambda c: c.data and c.data.startswith("gps|"))
async def cb_gp_switch(call: CallbackQuery):
    parts = call.data.split("|")
    preg_id, col = int(parts[1]), parts[2]
    state = GENDER_PARTIES.get(preg_id)
    if not state:
        await call.answer("Пати уже завершена.")
        return
    state["colors"][call.from_user.id] = col
    await call.answer("Выбрано: 💙" if col == "b" else "Выбрано: 💗")

@dp.callback_query(lambda c: c.data and c.data.startswith("gpc|"))
async def cb_gp_cell(call: CallbackQuery):
    parts = call.data.split("|")
    preg_id, idx = int(parts[1]), int(parts[2])
    state = GENDER_PARTIES.get(preg_id)
    if not state:
        await call.answer("Пати завершена.")
        return
    if state["cells"][idx]:
        await call.answer("Клетка уже занята!")
        return
    col = state["colors"].get(call.from_user.id, "b")
    state["cells"][idx] = col
    try:
        await call.message.edit_reply_markup(reply_markup=build_gp_kb(preg_id))
    except Exception:
        pass
    await call.answer()

async def finalize_gender_party(preg_id: int, message: Message):
    await asyncio.sleep(120)
    state = GENDER_PARTIES.pop(preg_id, None)
    if not state:
        return
    genders = state["genders"].split(",")
    twins = state["twins"]
    if not twins:
        col = "b" if genders[0] == "boy" else "p"
        final_cells = [col] * 49
        result_text = "👦 Мальчик!" if col == "b" else "👧 Девочка!"
    else:
        g1, g2 = genders[0], genders[1] if len(genders) > 1 else genders[0]
        if g1 == g2:
            col = "b" if g1 == "boy" else "p"
            final_cells = [col] * 49
            result_text = "👦👦 Два мальчика!" if col == "b" else "👧👧 Две девочки!"
        else:
            final_cells = ["b" if ((r + c) % 2 == 0) else "p" for r in range(7) for c in range(7)]
            result_text = "👦👧 Мальчик и девочка!"
    final_kb_rows = []
    for r in range(7):
        row = []
        for c in range(7):
            val = final_cells[r * 7 + c]
            row.append(InlineKeyboardButton(text="💙" if val == "b" else "💗", callback_data="gp_done"))
        final_kb_rows.append(row)
    try:
        await message.edit_text(f"🎊 <b>Итог гендер-пати: {result_text}</b>", reply_markup=InlineKeyboardMarkup(inline_keyboard=final_kb_rows))
    except Exception:
        try:
            await message.edit_reply_markup(reply_markup=None)
        except Exception:
            pass
    try:
        await message.answer(f"🎊 Гендер-пати завершена! {result_text}")
    except Exception:
        pass

@dp.callback_query(lambda c: c.data == "gp_done")
async def cb_gp_done(call: CallbackQuery):
    await call.answer("Пати завершена")

@dp.message(Command("courses"))
async def cmd_courses(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала нужен брак.")
        return
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM pregnancies WHERE marriage_id=? AND born=0 ORDER BY id DESC LIMIT 1", (mar["id"],))
        preg = await cur.fetchone()
        if not preg:
            await message.answer("Курсы только для беременных пар.")
            return
        if now - (preg["last_course_ts"] or 0) < 86400:
            await message.answer("Сегодня курсы уже пройдены.")
            return
        if not await spend_family_coins(message.chat.id, message.from_user.id, 100):
            await message.answer("Не хватает 100 монет на курсы.")
            return
        await db.execute("UPDATE pregnancies SET last_course_ts=?, courses_done=courses_done+1 WHERE id=?", (now, preg["id"]))
        await db.commit()
    a, b = sorted((mar["user_a"], mar["user_b"]))
    row = await get_sympathy(message.chat.id, a, b)
    base = row[0] if row else 15
    new_score = min(300, base + 4)
    await set_sympathy(message.chat.id, a, b, new_score)
    await message.answer("📚 Курсы для беременных: учимся дышать вместе. +4 симпатии.")
    await check_sympathy_300(message.chat.id, a, b, new_score)

# ------------------ События дня ------------------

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
            await db.execute("UPDATE users SET work_blocked_date=? WHERE user_id=?", (today_str(), message.from_user.id))
        await db.execute("UPDATE users SET last_event_ts=? WHERE user_id=?", (now, message.from_user.id))
        await db.commit()
    msg = text.format(user=safe(message.from_user.first_name), partner="супруг(а)", child="ребёнок", amount=abs(amount), delta=abs(amount))
    await message.answer(f"🎲 {msg}\n{fmt_coins(new_coins)}")

# ------------------ API для Mini App ------------------

async def get_parent_and_child(chat_id: int, user_id: int, child_id: int = 0):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)", (chat_id, user_id, user_id))
        marriage = await cur.fetchone()
        if not marriage:
            return None, None
        if child_id:
            cur = await db.execute("SELECT * FROM children WHERE id=? AND marriage_id=? AND taken_by_service=0", (child_id, marriage["id"]))
        else:
            cur = await db.execute("SELECT * FROM children WHERE marriage_id=? AND taken_by_service=0 ORDER BY id DESC LIMIT 1", (marriage["id"],))
        child = await cur.fetchone()
        return dict(marriage), dict(child) if child else None

async def apply_decay_and_get_child(chat_id: int, user_id: int, child_id: int = 0):
    marriage, child = await get_parent_and_child(chat_id, user_id, child_id)
    if not child:
        return marriage, None
    now = int(time.time())
    last_upd = child["last_stats_update"] or now
    elapsed_h = max(0.0, (now - last_upd) / 3600.0)
    hunger = float(child["hunger"])
    energy = float(child["energy"])
    happiness = float(child["happiness"])
    health = float(child["health"])
    if elapsed_h > 0:
        hunger = max(0, min(100, round(hunger - 4.0 * elapsed_h)))
        energy = max(0, min(100, round(energy - 3.0 * elapsed_h)))
        happiness = max(0, min(100, round(happiness - 2.0 * elapsed_h)))
        health_rate = 5.0 if (hunger < 20 or energy < 20) else 1.0
        health = max(0, min(100, round(health - health_rate * elapsed_h)))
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

@app.get("/api/children")
async def api_children(chat_id: int = Query(...), user_id: int = Query(...)):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)", (chat_id, user_id, user_id))
        mar = await cur.fetchone()
        if not mar:
            return JSONResponse({"ok": False, "error": "no_marriage"}, status_code=404)
        cur = await db.execute("SELECT * FROM children WHERE marriage_id=? AND taken_by_service=0 ORDER BY id", (mar["id"],))
        kids = [dict(r) for r in await cur.fetchall()]
    return {"ok": True, "children": [
        {"id": k["id"], "name": k["name"], "gender": k["gender"] or "", "age_days": k["age_days"]} for k in kids
    ]}

@app.get("/api/child")
async def api_child(chat_id: int = Query(...), user_id: int = Query(...), child_id: int = Query(0)):
    marriage, res = await apply_decay_and_get_child(chat_id, user_id, child_id)
    if not marriage or not res:
        return JSONResponse({"ok": False, "error": "no_child"}, status_code=404)
    await check_birth(marriage["id"], chat_id)
    child, unlocks = res
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row_u = await cur.fetchone()
        personal_coins = row_u["coins"] if row_u else 0
        spouse_id = marriage["user_b"] if marriage["user_a"] == user_id else marriage["user_a"]
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (spouse_id,))
        row_s = await cur.fetchone()
        spouse_coins = row_s["coins"] if row_s else 0
    coins_display = marriage["shared_coins"] if marriage["shared_budget"] == 1 else personal_coins
    unlocked_clothes = ["0"]
    unlocked_hats = []
    for t, i in unlocks:
        if t == "clothes":
            unlocked_clothes.append(str(i))
        elif t == "hat":
            unlocked_hats.append(str(i))
    is_sad = child["hunger"] < 25 or child["energy"] < 25 or child["happiness"] < 25 or child["health"] < 25
    return {
        "ok": True,
        "child": {
            "id": child["id"], "name": child["name"], "gender": child["gender"] or "",
            "age_days": child["age_days"],
            "hunger": child["hunger"], "energy": child["energy"], "happiness": child["happiness"], "health": child["health"],
            "skin": str(child["skin"]), "hair": str(child["hair"]),
            "clothes": str(child["clothes"] or "0"), "hat": str(child["hat"] or ""),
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
        "coins_user": coins_display, "coins_spouse": spouse_coins,
        "shared_budget": bool(marriage["shared_budget"]),
        "unlocked_clothes": unlocked_clothes, "unlocked_hats": unlocked_hats,
    }

async def deduct_family_coins(chat_id: int, user_id: int, amount: int) -> bool:
    if amount <= 0:
        return True
    marriage = await get_marriage_full(chat_id, user_id)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        if marriage and marriage["shared_budget"] == 1:
            if marriage["shared_coins"] >= amount:
                await db.execute("UPDATE marriages SET shared_coins = shared_coins - ? WHERE id=?", (amount, marriage["id"]))
                await db.commit()
                return True
            return False
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if row and row["coins"] >= amount:
            await db.execute("UPDATE users SET coins = coins - ? WHERE user_id=?", (amount, user_id))
            await db.commit()
            return True
    return False

class CareReq(BaseModel):
    chat_id: int
    user_id: int
    action: str
    child_id: int = 0

@app.post("/api/child/care")
async def api_child_care(req: CareReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id, req.child_id)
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
    child_id: int = 0

@app.post("/api/child/customize")
async def api_child_customize(req: CustomizeReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id, req.child_id)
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
            "UPDATE children SET skin=?, hair=?, clothes=?, hat=?, hair_color=?, hair_light=?, eye_color=?, eye_light=? WHERE id=?",
            (skin, str(req.hair), str(req.clothes), str(req.hat), req.hair_color, int(req.hair_light), req.eye_color, int(req.eye_light), child["id"])
        )
        await db.commit()
    return {"ok": True}

class BuyReq(BaseModel):
    chat_id: int
    user_id: int
    item_type: str
    item_id: str
    child_id: int = 0

@app.post("/api/child/buy")
async def api_child_buy(req: BuyReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id, req.child_id)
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
    if not await deduct_family_coins(req.chat_id, req.user_id, 10):
        return JSONResponse({"ok": False, "error": "no_coins"}, status_code=400)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO child_unlocks (child_id, item_type, item_id, bought_by, created_at) VALUES (?, ?, ?, ?, ?)",
            (child["id"], item_type, item_id, req.user_id, int(time.time()))
        )
        await db.commit()
    return {"ok": True}

class WorkFinishReq(BaseModel):
    chat_id: int
    user_id: int
    profession: str
    earned: int

@app.post("/api/work/finish")
async def api_work_finish(req: WorkFinishReq):
    if req.earned < 0 or req.earned > 600:
        return JSONResponse({"ok": False, "error": "bad_earned"}, status_code=400)
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT work_blocked_date, coins FROM users WHERE user_id=?", (req.user_id,))
        u = await cur.fetchone()
        if not u:
            await db.execute("INSERT OR IGNORE INTO users (user_id) VALUES (?)", (req.user_id,))
            await db.commit()
            cur = await db.execute("SELECT work_blocked_date, coins FROM users WHERE user_id=?", (req.user_id,))
            u = await cur.fetchone()
        if u and u["work_blocked_date"] == today_str():
            return JSONResponse({"ok": False, "error": "work_blocked"}, status_code=400)
        if req.earned == 0:
            return {"ok": True, "coins": u["coins"] if u else 0}
        mar = await get_marriage_full(req.chat_id, req.user_id)
        if mar and mar["shared_budget"] == 1:
            await db.execute("UPDATE marriages SET shared_coins = shared_coins + ? WHERE id=?", (req.earned, mar["id"]))
            await db.commit()
            cur = await db.execute("SELECT shared_coins FROM marriages WHERE id=?", (mar["id"],))
            new_bal = (await cur.fetchone())["shared_coins"]
        else:
            await db.execute("UPDATE users SET coins = coins + ? WHERE user_id=?", (req.earned, req.user_id))
            await db.commit()
            cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (req.user_id,))
            new_bal = (await cur.fetchone())["coins"]
    return {"ok": True, "coins": new_bal}

class AlbumAddReq(BaseModel):
    chat_id: int
    user_id: int
    child_id: int
    caption: str = ""
    image_data: str

@app.post("/api/album/add")
async def api_album_add(req: AlbumAddReq):
    marriage, res = await apply_decay_and_get_child(req.chat_id, req.user_id, req.child_id)
    if not marriage or not res:
        return JSONResponse({"ok": False, "error": "no_child"}, status_code=404)
    if not req.image_data or not req.image_data.startswith("data:image/"):
        return JSONResponse({"ok": False, "error": "bad_image"}, status_code=400)
    if len(req.image_data) > 3_000_000:
        return JSONResponse({"ok": False, "error": "too_big"}, status_code=413)
    child, _ = res
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO album (marriage_id, chat_id, child_id, caption, image_data, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (marriage["id"], req.chat_id, child["id"], (req.caption or "")[:120], req.image_data, int(time.time()))
        )
        aid = cur.lastrowid
        await db.commit()
    return {"ok": True, "id": aid}

@app.get("/api/album")
async def api_album(chat_id: int = Query(...), user_id: int = Query(...), child_id: int = Query(0)):
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute(
            "SELECT * FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)",
            (chat_id, user_id, user_id)
        )
        mar = await cur.fetchone()
        if not mar:
            return JSONResponse({"ok": False, "error": "no_marriage"}, status_code=404)
        if child_id:
            cur = await db.execute(
                "SELECT id, child_id, caption, image_data, created_at FROM album WHERE marriage_id=? AND child_id=? ORDER BY id DESC LIMIT 40",
                (mar["id"], child_id)
            )
        else:
            cur = await db.execute(
                "SELECT id, child_id, caption, image_data, created_at FROM album WHERE marriage_id=? ORDER BY id DESC LIMIT 40",
                (mar["id"],)
            )
        photos = [dict(r) for r in await cur.fetchall()]
    return {"ok": True, "photos": photos}

# ------------------ Тестовые команды ------------------

@dp.message(Command("test_coins"))
async def cmd_test_coins(message: Message):
    await get_or_create_user(message.from_user.id, message.from_user.username)
    await add_coins(message.from_user.id, 10000)
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if mar and mar["shared_budget"] == 1:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute("UPDATE marriages SET shared_coins = shared_coins + 10000 WHERE id=?", (mar["id"],))
            await db.commit()
    await message.answer("💰 Начислено <b>10000 монет</b> для теста!")

@dp.message(Command("test_marry"))
async def cmd_test_marry(message: Message):
    partner_id = message.from_user.id
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.id != message.from_user.id:
            partner_id = message.reply_to_message.from_user.id
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE marriages SET active=0 WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)", (message.chat.id, message.from_user.id, message.from_user.id))
        cur = await db.execute(
            "INSERT INTO marriages (chat_id, user_a, user_b, tier, shared_budget, budget_chosen, active, created_at) VALUES (?, ?, ?, 700, 0, 1, 1, ?)",
            (message.chat.id, message.from_user.id, partner_id, now)
        )
        mid = cur.lastrowid
        cur = await db.execute("SELECT user_id, coins FROM users WHERE user_id IN (?, ?)", (message.from_user.id, partner_id))
        rows = await cur.fetchall()
        total = sum(r[1] for r in rows)
        await db.execute("UPDATE users SET coins=0 WHERE user_id IN (?, ?)", (message.from_user.id, partner_id))
        await db.execute("UPDATE marriages SET shared_budget=1, shared_coins=? WHERE id=?", (total, mid))
        await db.commit()
    await message.answer(f"💍 Тестовый брак создан (ID {mid}, общий бюджет {total}🪙).")

@dp.message(Command("test_budget"))
async def cmd_test_budget(message: Message):
    arg = (message.text or "").split(maxsplit=1)
    mode = arg[1].strip().lower() if len(arg) > 1 else "shared"
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала /test_marry")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        if mode == "separate":
            await db.execute("UPDATE marriages SET shared_budget=0, budget_chosen=1 WHERE id=?", (mar["id"],))
        else:
            cur = await db.execute("SELECT SUM(coins) FROM users WHERE user_id IN (?, ?)", (mar["user_a"], mar["user_b"]))
            row = await cur.fetchone()
            total = row[0] or 0
            await db.execute("UPDATE users SET coins=0 WHERE user_id IN (?, ?)", (mar["user_a"], mar["user_b"]))
            await db.execute("UPDATE marriages SET shared_budget=1, budget_chosen=1, shared_coins=? WHERE id=?", (total, mar["id"]))
        await db.commit()
    await message.answer(f"💳 Бюджет: <b>{'общий' if mode != 'separate' else 'раздельный'}</b>")

@dp.message(Command("test_pregnant"))
async def cmd_test_pregnant(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала /test_marry")
        return
    args = (message.text or "").split()[1:]
    days = 0
    twins = 0
    for a in args:
        if a.isdigit():
            days = int(a)
        elif a.lower() in ("twins", "двойня"):
            twins = 1
    now = int(time.time())
    conceived = now - days * 86400
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE pregnancies SET born=1 WHERE marriage_id=? AND born=0", (mar["id"],))
        cur = await db.execute(
            "INSERT INTO pregnancies (marriage_id, chat_id, conceived_at, due_at, known, test_at, twins, born) VALUES (?, ?, ?, ?, 0, 0, ?, 0)",
            (mar["id"], message.chat.id, conceived, conceived + 14 * 86400, twins)
        )
        pid = cur.lastrowid
        await db.commit()
    await message.answer(f"🤰 Тестовая беременность создана (ID {pid}, день {(now - conceived)//86400 + 1}, двойня: {'да' if twins else 'нет'}).")

@dp.message(Command("test_birth"))
async def cmd_test_birth(message: Message):
    mar = await get_marriage_full(message.chat.id, message.from_user.id)
    if not mar:
        await message.answer("Сначала /test_marry")
        return
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("UPDATE pregnancies SET due_at=? WHERE marriage_id=? AND born=0", (int(time.time()) - 1, mar["id"]))
        await db.commit()
    await check_birth(mar["id"], message.chat.id)
    await message.answer("👶 Роды запущены!")

@dp.message(Command("test_cd"))
async def cmd_test_cd(message: Message):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM divorce_cooldowns WHERE chat_id=?", (message.chat.id,))
        await db.execute("UPDATE marriages SET last_conceive_attempt=0, last_birth_ts=0 WHERE chat_id=?", (message.chat.id,))
        await db.execute("UPDATE users SET last_event_ts=0, last_bonus_ts=0, work_blocked_date=NULL WHERE user_id=?", (message.from_user.id,))
        await db.execute("UPDATE children SET last_feed_ts=0, last_sleep_ts=0, last_play_ts=0, last_walk_ts=0, last_doctor_ts=0 WHERE marriage_id IN (SELECT id FROM marriages WHERE chat_id=?)", (message.chat.id,))
        await db.commit()
    await message.answer("⏱ Все кулдауны сброшены!")

@dp.message(Command("test_card"))
async def cmd_test_card(message: Message):
    arg = (message.text or "").split(maxsplit=1)
    tier = 100
    if len(arg) > 1 and arg[1].strip() in ("100", "300", "700"):
        tier = int(arg[1].strip())
    partner_name = "Партнёр"
    partner_id = 0
    if message.reply_to_message and message.reply_to_message.from_user:
        partner_id = message.reply_to_message.from_user.id
        partner_name = message.reply_to_message.from_user.first_name
    photo, caption = await generate_wedding_card(tier, message.from_user.id, message.from_user.first_name, partner_id, partner_name)
    if photo:
        await message.answer_photo(photo=photo, caption=caption)
    else:
        await message.answer("Не найдены шаблоны Zags1/2/3.png в assets/zags/")

@dp.message(Command("test_child"))
async def cmd_test_child(message: Message):
    partner_id = None
    if message.reply_to_message and message.reply_to_message.from_user:
        if message.reply_to_message.from_user.id != message.from_user.id:
            partner_id = message.reply_to_message.from_user.id
    child_id, marriage_id = await get_or_create_test_child(message.chat.id, message.from_user.id, partner_id)
    await send_with_menu_button(message, f"👶 Тестовый ребёнок готов (ID {child_id}).", message.chat.id)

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