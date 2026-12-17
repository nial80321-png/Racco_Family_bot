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
    UNIQUE(chat_id, user_a, user_b)
);

CREATE TABLE IF NOT EXISTS marriages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id INTEGER NOT NULL,
    user_a INTEGER NOT NULL,
    user_b INTEGER NOT NULL,
    tier INTEGER DEFAULT 100,
    shared_budget INTEGER DEFAULT 0,
    active INTEGER DEFAULT 1,
    reward_300_claimed INTEGER DEFAULT 0,
    divorce_cooldown_until INTEGER DEFAULT 0,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS children (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    marriage_id INTEGER NOT NULL,
    name TEXT DEFAULT 'Малыш',
    stage TEXT DEFAULT 'infant',
    age_days INTEGER DEFAULT 0,
    hunger INTEGER DEFAULT 80,
    energy INTEGER DEFAULT 80,
    happiness INTEGER DEFAULT 80,
    health INTEGER DEFAULT 80,
    skin TEXT DEFAULT 'light',
    hair TEXT DEFAULT 'short',
    eyes TEXT DEFAULT 'brown',
    clothes TEXT DEFAULT 'onesie',
    taken_by_service INTEGER DEFAULT 0,
    born_at INTEGER NOT NULL
);
"""

async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.executescript(SCHEMA)
        await db.commit()

async def get_or_create_user(user_id: int, username: str):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO users (user_id, username) VALUES (?, ?)",
            (user_id, username or "unknown")
        )
        await db.commit()
        cur = await db.execute("SELECT coins, last_bonus_ts, last_event_ts, work_blocked_date FROM users WHERE user_id=?", (user_id,))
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