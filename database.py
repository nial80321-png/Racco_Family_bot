import aiosqlite
import time
from config import DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    user_id INTEGER PRIMARY KEY,
    username TEXT,
    coins INTEGER DEFAULT 200,
    last_bonus_ts INTEGER DEFAULT 0,
    last_event_ts INTEGER DEFAULT 0,
    work_blocked_date TEXT DEFAULT NULL
);

CREATE TABLE IF NOT EXISTS sympathy (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_a INTEGER NOT NULL,
    user_b INTEGER NOT NULL,
    score INTEGER DEFAULT 15,
    last_interaction INTEGER DEFAULT 0,
    last_flirt_ts INTEGER DEFAULT 0,
    last_date_ts INTEGER DEFAULT 0,
    reject_cooldown_until INTEGER DEFAULT 0,
    UNIQUE(chat_id, user_a, user_b)
);

CREATE TABLE IF NOT EXISTS marriages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_a INTEGER NOT NULL,
    user_b INTEGER NOT NULL,
    tier INTEGER DEFAULT 100,
    shared_budget INTEGER DEFAULT 0,
    budget_chosen INTEGER DEFAULT 1,
    shared_coins INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1,
    reward_300_claimed INTEGER DEFAULT 0,
    divorce_cooldown_until INTEGER DEFAULT 0,
    last_conceive_attempt INTEGER DEFAULT 0,
    last_birth_ts INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS budget_votes (
    marriage_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    choice TEXT NOT NULL,
    PRIMARY KEY (marriage_id, user_id)
);

CREATE TABLE IF NOT EXISTS divorce_cooldowns (
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    until_ts INTEGER NOT NULL,
    PRIMARY KEY (chat_id, user_id)
);

CREATE TABLE IF NOT EXISTS pregnancies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marriage_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    conceived_at INTEGER NOT NULL,
    due_at INTEGER NOT NULL,
    known INTEGER DEFAULT 0,
    test_at INTEGER DEFAULT 0,
    twins INTEGER DEFAULT 0,
    gender TEXT DEFAULT '',
    gender_revealed INTEGER DEFAULT 0,
    uzy_done TEXT DEFAULT '',
    last_course_ts INTEGER DEFAULT 0,
    courses_done INTEGER DEFAULT 0,
    born INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS children (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marriage_id INTEGER NOT NULL,
    name TEXT DEFAULT 'Малыш',
    gender TEXT DEFAULT '',
    stage TEXT DEFAULT 'infant',
    age_days INTEGER DEFAULT 1,
    hunger INTEGER DEFAULT 80,
    energy INTEGER DEFAULT 80,
    happiness INTEGER DEFAULT 80,
    health INTEGER DEFAULT 80,
    skin TEXT DEFAULT '2',
    hair TEXT DEFAULT '01',
    eyes TEXT DEFAULT 'blue',
    clothes TEXT DEFAULT '0',
    hat TEXT DEFAULT '',
    hair_color TEXT DEFAULT '#5a3e28',
    hair_light INTEGER DEFAULT 45,
    eye_color TEXT DEFAULT '#3c8bd9',
    eye_light INTEGER DEFAULT 50,
    last_stats_update INTEGER DEFAULT 0,
    last_feed_ts INTEGER DEFAULT 0,
    last_sleep_ts INTEGER DEFAULT 0,
    last_play_ts INTEGER DEFAULT 0,
    last_walk_ts INTEGER DEFAULT 0,
    last_doctor_ts INTEGER DEFAULT 0,
    taken_by_service INTEGER DEFAULT 0,
    born_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS child_unlocks (
    child_id INTEGER NOT NULL,
    item_type TEXT NOT NULL,
    item_id TEXT NOT NULL,
    bought_by INTEGER,
    created_at INTEGER,
    PRIMARY KEY (child_id, item_type, item_id)
);

CREATE TABLE IF NOT EXISTS album (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marriage_id INTEGER NOT NULL,
    chat_id INTEGER NOT NULL,
    child_id INTEGER NOT NULL,
    caption TEXT DEFAULT '',
    image_data TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS dates_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_a INTEGER NOT NULL,
    user_b INTEGER NOT NULL,
    place TEXT NOT NULL,
    event_text TEXT,
    delta INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);
"""

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        alters = [
            ("marriages", "shared_coins", "INTEGER DEFAULT 0"),
            ("marriages", "budget_chosen", "INTEGER DEFAULT 1"),
            ("marriages", "last_conceive_attempt", "INTEGER DEFAULT 0"),
            ("marriages", "last_birth_ts", "INTEGER DEFAULT 0"),
            ("pregnancies", "gender_revealed", "INTEGER DEFAULT 0"),
            ("pregnancies", "uzy_done", "TEXT DEFAULT ''"),
            ("children", "gender", "TEXT DEFAULT ''"),
            ("children", "hat", "TEXT DEFAULT ''"),
            ("children", "hair_color", "TEXT DEFAULT '#5a3e28'"),
            ("children", "hair_light", "INTEGER DEFAULT 45"),
            ("children", "eye_color", "TEXT DEFAULT '#3c8bd9'"),
            ("children", "eye_light", "INTEGER DEFAULT 50"),
            ("children", "last_stats_update", "INTEGER DEFAULT 0"),
            ("children", "last_feed_ts", "INTEGER DEFAULT 0"),
            ("children", "last_sleep_ts", "INTEGER DEFAULT 0"),
            ("children", "last_play_ts", "INTEGER DEFAULT 0"),
            ("children", "last_walk_ts", "INTEGER DEFAULT 0"),
            ("children", "last_doctor_ts", "INTEGER DEFAULT 0"),
        ]
        for table, col, definition in alters:
            try:
                await db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {definition}")
            except Exception:
                pass
        await db.commit()

async def get_or_create_user(user_id: int, username: str):
    uname = username or "unknown"
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            """INSERT INTO users (user_id, username) VALUES (?, ?)
               ON CONFLICT(user_id) DO UPDATE SET username=excluded.username""",
            (user_id, uname)
        )
        await db.commit()
        cur = await db.execute(
            "SELECT coins, last_bonus_ts, last_event_ts, work_blocked_date FROM users WHERE user_id=?",
            (user_id,)
        )
        return await cur.fetchone()

async def get_user_by_username(username: str):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT user_id, username FROM users WHERE LOWER(username)=LOWER(?)",
            (username,)
        )
        return await cur.fetchone()

async def add_coins(user_id: int, delta: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if not row:
            return 0
        new_val = max(0, row[0] + delta)
        await db.execute("UPDATE users SET coins=? WHERE user_id=?", (new_val, user_id))
        await db.commit()
        return new_val

async def spend_coins(user_id: int, amount: int) -> bool:
    if amount <= 0:
        return True
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute("SELECT coins FROM users WHERE user_id=?", (user_id,))
        row = await cur.fetchone()
        if not row or row[0] < amount:
            return False
        await db.execute("UPDATE users SET coins=coins-? WHERE user_id=?", (amount, user_id))
        await db.commit()
        return True

async def get_sympathy(chat_id: int, u1: int, u2: int):
    a, b = sorted((u1, u2))
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT score, last_flirt_ts, last_date_ts, reject_cooldown_until FROM sympathy WHERE chat_id=? AND user_a=? AND user_b=?",
            (chat_id, a, b)
        )
        return await cur.fetchone()

async def set_sympathy(chat_id: int, u1: int, u2: int, score: int, last_date_ts: int = None, reject_until: int = None):
    a, b = sorted((u1, u2))
    now = int(time.time())
    score = min(300, max(0, score))
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id FROM sympathy WHERE chat_id=? AND user_a=? AND user_b=?",
            (chat_id, a, b)
        )
        row = await cur.fetchone()
        if row:
            if last_date_ts is not None and reject_until is not None:
                await db.execute(
                    "UPDATE sympathy SET score=?, last_interaction=?, last_date_ts=?, reject_cooldown_until=? WHERE id=?",
                    (score, now, last_date_ts, reject_until, row[0])
                )
            elif last_date_ts is not None:
                await db.execute(
                    "UPDATE sympathy SET score=?, last_interaction=?, last_date_ts=? WHERE id=?",
                    (score, now, last_date_ts, row[0])
                )
            elif reject_until is not None:
                await db.execute(
                    "UPDATE sympathy SET score=?, last_interaction=?, reject_cooldown_until=? WHERE id=?",
                    (score, now, reject_until, row[0])
                )
            else:
                await db.execute(
                    "UPDATE sympathy SET score=?, last_interaction=? WHERE id=?",
                    (score, now, row[0])
                )
        else:
            await db.execute(
                "INSERT INTO sympathy (chat_id, user_a, user_b, score, last_interaction, last_date_ts, reject_cooldown_until) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chat_id, a, b, score, now, last_date_ts or 0, reject_until or 0)
            )
        await db.commit()

async def log_date(chat_id: int, u1: int, u2: int, place: str, event_text: str, delta: int):
    a, b = sorted((u1, u2))
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "INSERT INTO dates_log (chat_id, user_a, user_b, place, event_text, delta, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (chat_id, a, b, place, event_text, delta, int(time.time()))
        )
        await db.commit()
        return cur.lastrowid

async def get_active_marriage(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id, user_a, user_b, shared_budget, shared_coins FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)",
            (chat_id, user_id, user_id)
        )
        return await cur.fetchone()

async def get_or_create_test_child(chat_id: int, user_id: int, partner_id: int = None):
    now = int(time.time())
    async with aiosqlite.connect(DB_PATH) as db:
        cur = await db.execute(
            "SELECT id, user_a, user_b FROM marriages WHERE chat_id=? AND active=1 AND (user_a=? OR user_b=?)",
            (chat_id, user_id, user_id)
        )
        marriage = await cur.fetchone()
        if not marriage:
            u2 = partner_id if partner_id and partner_id != user_id else user_id
            cur = await db.execute(
                "INSERT INTO marriages (chat_id, user_a, user_b, tier, shared_budget, budget_chosen, active, created_at) VALUES (?, ?, ?, 100, 0, 1, 1, ?)",
                (chat_id, user_id, u2, now)
            )
            marriage_id = cur.lastrowid
            await db.commit()
        else:
            marriage_id = marriage[0]
            if marriage[1] == marriage[2] and partner_id and partner_id != user_id:
                await db.execute(
                    "UPDATE marriages SET user_a=?, user_b=? WHERE id=?",
                    (marriage[1], partner_id, marriage_id)
                )
                await db.commit()
        cur = await db.execute(
            "SELECT id FROM children WHERE marriage_id=? AND taken_by_service=0 ORDER BY id DESC LIMIT 1",
            (marriage_id,)
        )
        child = await cur.fetchone()
        if child:
            return child[0], marriage_id
        cur = await db.execute(
            """INSERT INTO children
               (marriage_id, name, gender, stage, age_days, hunger, energy, happiness, health,
                skin, hair, clothes, hat, hair_color, hair_light, eye_color, eye_light,
                last_stats_update, born_at)
               VALUES (?, 'Малыш', '', 'infant', 3, 80, 80, 80, 80,
                       '2', '01', '0', '', '#5a3e28', 45, '#3c8bd9', 50, ?, ?)""",
            (marriage_id, now, now)
        )
        child_id = cur.lastrowid
        await db.commit()
        return child_id, marriage_id