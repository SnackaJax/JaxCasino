"""SQLite storage for balances, stats, settings, escrowed bets and the lottery."""
import asyncio
import contextlib
import json
import logging
import time
from typing import Any

import aiosqlite

import config
from utils import bignum

log = logging.getLogger("jaxcasino.db")

# Credit amounts (balances, bets, payouts, logs) are in columns without a type: whole numbers that fit in 64 bits are
# stored as INTEGER, bigger ones as their exact digits in TEXT, and SQL that does sums with them uses the exact
# functions from utils/bignum.py (big_add, big_sub, big_cmp, big_key, and an exact SUM). That's what lets a balance
# grow past SQLite's INTEGER limit (about 9.22e18) without overflowing or losing precision.
# Players an admin hid from the leaderboard: a per-server setting, a JSON list of user ids (as strings).
LEADERBOARD_HIDDEN = "leaderboard_hidden"
# SQL filter for a users query: leaves those players out. Takes the guild id as a parameter.
NOT_HIDDEN = ("user_id NOT IN (SELECT CAST(j.value AS INTEGER) FROM settings s, json_each(s.value) j "
              f"WHERE s.guild_id=? AND s.key='{LEADERBOARD_HIDDEN}')")

# A player's own stats (/stats, the admin panel's player page) count only what happened after their last stats reset
# (/resetstats or the admin panel; stats_resets table). SQL filter for a query on `table` (which has guild_id, user_id
# and ts columns). The rows themselves are kept, so the server's stats don't change.
def after_stats_reset(table: str) -> str:
    return (f"{table}.ts >= COALESCE((SELECT r.ts FROM stats_resets r WHERE r.guild_id={table}.guild_id "
            f"AND r.user_id={table}.user_id), 0)")


# Players an admin left out of the stats: a per-server setting, a JSON list of user ids (as strings). Their games and
# credits don't count in /serverstats or the admin panel's overview, insights and games pages (their own /stats, their
# player page and the panel's player list and activity still show them). The stats read these counted_<table> views
# instead of the tables. They're TEMP (made per connection, never stored), so table migrations never trip over them.
STATS_EXCLUDED = "stats_excluded"
STATS_VIEWS = f"""
CREATE TEMP VIEW IF NOT EXISTS stats_excluded AS
    SELECT s.guild_id AS guild_id, CAST(j.value AS INTEGER) AS user_id
    FROM main.settings s, json_each(s.value) j WHERE s.key='{STATS_EXCLUDED}';
""" + "".join(f"""
CREATE TEMP VIEW IF NOT EXISTS counted_{t} AS
    SELECT * FROM main.{t} WHERE (guild_id, user_id) NOT IN (SELECT guild_id, user_id FROM stats_excluded);
""" for t in ("game_log", "money_log", "balance_log", "users", "escrow", "admin_log"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    guild_id      INTEGER NOT NULL,
    user_id       INTEGER NOT NULL,
    balance NOT NULL,
    last_daily    REAL    NOT NULL DEFAULT 0,
    games_played  INTEGER NOT NULL DEFAULT 0,
    wins          INTEGER NOT NULL DEFAULT 0,
    losses        INTEGER NOT NULL DEFAULT 0,
    total_wagered NOT NULL DEFAULT 0,
    total_won NOT NULL DEFAULT 0,
    biggest_win NOT NULL DEFAULT 0,
    PRIMARY KEY (guild_id, user_id)
);
CREATE TABLE IF NOT EXISTS settings (
    guild_id INTEGER NOT NULL,
    key      TEXT    NOT NULL,
    value    TEXT    NOT NULL,
    PRIMARY KEY (guild_id, key)
);
-- Credits that have been taken from a player for a game that has not finished yet.
-- Anything left here when the bot starts is refunded (e.g. after a crash/restart mid-game).
CREATE TABLE IF NOT EXISTS escrow (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    amount NOT NULL,
    game     TEXT    NOT NULL,
    created  REAL    NOT NULL,
    bought_in                    -- the first stake; at a poker table the difference with amount is won or lost
);
CREATE TABLE IF NOT EXISTS lottery (
    guild_id   INTEGER PRIMARY KEY,
    pot NOT NULL DEFAULT 0,
    draw_at    REAL    NOT NULL,
    channel_id INTEGER
);
-- One row per finished game (poker: one row per table session, buy-in vs cash-out).
CREATE TABLE IF NOT EXISTS game_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    game     TEXT    NOT NULL,
    wagered NOT NULL,
    payout NOT NULL,
    ts       REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS game_log_guild_ts ON game_log (guild_id, ts);
-- Credits that entered or moved around the economy outside of games: claims, admin changes, payments.
-- For kind 'pay', user_id is the sender and other_id the recipient.
CREATE TABLE IF NOT EXISTS money_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER,
    kind     TEXT    NOT NULL,
    amount NOT NULL,
    ts       REAL    NOT NULL,
    other_id INTEGER
);
CREATE INDEX IF NOT EXISTS money_log_guild_ts ON money_log (guild_id, ts);
CREATE TABLE IF NOT EXISTS lottery_tickets (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    tickets  INTEGER NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
-- Fighting chickens for /cockfight, bought in the shop. One per player; the row is deleted when it dies.
CREATE TABLE IF NOT EXISTS chickens (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    wins     INTEGER NOT NULL DEFAULT 0,
    born     REAL    NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
-- Every balance change, written by the triggers below, for the balance graph in /stats.
-- source is NULL for live rows and 'rebuilt' for history reconstructed from game_log/money_log.
CREATE TABLE IF NOT EXISTS balance_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    ts       REAL    NOT NULL,
    balance NOT NULL,
    delta NOT NULL,
    source   TEXT
);
CREATE INDEX IF NOT EXISTS balance_log_user_ts ON balance_log (guild_id, user_id, ts);
CREATE TRIGGER IF NOT EXISTS balance_log_on_update AFTER UPDATE OF balance ON users
WHEN NEW.balance != OLD.balance
BEGIN
    INSERT INTO balance_log (guild_id, user_id, ts, balance, delta)
    VALUES (NEW.guild_id, NEW.user_id, (julianday('now') - 2440587.5) * 86400.0, NEW.balance,
            big_sub(NEW.balance, OLD.balance));
END;
CREATE TRIGGER IF NOT EXISTS balance_log_on_insert AFTER INSERT ON users
BEGIN
    INSERT INTO balance_log (guild_id, user_id, ts, balance, delta)
    VALUES (NEW.guild_id, NEW.user_id, (julianday('now') - 2440587.5) * 86400.0, NEW.balance, NEW.balance);
END;
-- Shop effects that finish later: "unmute" (end of a bought voice mute) and "randomkick" (a hidden
-- random disconnect). Kept here so they survive a bot restart.
CREATE TABLE IF NOT EXISTS shop_jobs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id  INTEGER NOT NULL,
    kind      TEXT    NOT NULL,
    due       REAL    NOT NULL,
    target_id INTEGER,
    buyer_id  INTEGER NOT NULL,
    cost NOT NULL
);
-- Balance changes made in the admin panel (admin_panel/), with the balance before and after and an optional note.
-- The change itself is also in money_log (kind 'admin'), like an /admin command's.
CREATE TABLE IF NOT EXISTS admin_log (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    action   TEXT    NOT NULL,
    amount NOT NULL,
    before NOT NULL,
    after NOT NULL,
    note     TEXT,
    ts       REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS admin_log_guild_ts ON admin_log (guild_id, ts);
-- /crux: a player's self-chosen break from the bot and the Activity, until `until` (unix time). Only an admin
-- (/admin uncrux, or the admin panel) can end it early.
CREATE TABLE IF NOT EXISTS crux (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    until    REAL    NOT NULL,
    started  REAL    NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
-- Each player's longest winstreak per game (Activity blackjack and poker seats), and when they reached it.
CREATE TABLE IF NOT EXISTS streaks (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    game     TEXT    NOT NULL,
    best     INTEGER NOT NULL,
    ts       REAL    NOT NULL,
    PRIMARY KEY (guild_id, user_id, game)
);
-- Website logins ("Log in with Discord" on WEB_LOGIN_URL). Only a SHA-256 hash of the browser's login cookie is
-- kept, so a copy of the database can't be used to log in. Discord access tokens are never stored.
CREATE TABLE IF NOT EXISTS web_logins (
    token_hash TEXT    PRIMARY KEY,
    user_id    INTEGER NOT NULL,
    username   TEXT    NOT NULL,
    created    REAL    NOT NULL,
    expires    REAL    NOT NULL
);
CREATE INDEX IF NOT EXISTS web_logins_user ON web_logins (user_id);
-- When a player last reset their own stats (/resetstats, or the admin panel). Their games stay in game_log (the
-- server's stats keep counting them); their own stats count only from `ts` on. See after_stats_reset().
CREATE TABLE IF NOT EXISTS stats_resets (
    guild_id INTEGER NOT NULL,
    user_id  INTEGER NOT NULL,
    ts       REAL    NOT NULL,
    PRIMARY KEY (guild_id, user_id)
);
"""


# Every column that holds credits, per table.
MONEY_COLUMNS = {
    "users": ["balance", "total_wagered", "total_won", "biggest_win"],
    "escrow": ["amount"],
    "lottery": ["pot"],
    "game_log": ["wagered", "payout"],
    "money_log": ["amount"],
    "balance_log": ["balance", "delta"],
    "shop_jobs": ["cost"],
    "admin_log": ["amount", "before", "after"],
}


def _check_amount(amount: int) -> None:
    """Debits and transfers only take amounts of 0 or more: a negative amount would quietly add credits instead.
    Every caller already checks its input; this is a last line of defence."""
    if not isinstance(amount, int) or isinstance(amount, bool) or amount < 0:
        raise ValueError(f"invalid credit amount: {amount!r}")


class MoneyLock(asyncio.Lock):
    """The lock around everything that writes. When the work inside breaks off halfway (an error, or a cancelled task),
    whatever it hadn't committed is undone, so a change is always saved completely or not at all."""

    def __init__(self, db: "Database"):
        super().__init__()
        self._db = db

    async def __aexit__(self, exc_type, exc, tb) -> None:
        try:
            if exc_type is not None and self._db.conn is not None:
                # shielded: a second cancel mustn't stop it (it's already in the connection's queue by then)
                await asyncio.shield(asyncio.ensure_future(self._db.conn.rollback()))
        finally:
            self.release()


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None
        # A second, read-only connection for the statistics (the admin panel, /stats, /serverstats). Those queries take
        # seconds; on `conn` every bet would wait behind them. Never write through it. See _open_stats.
        self.stats_conn: aiosqlite.Connection | None = None
        self.lock = MoneyLock(self)
        # Extensions that keep credits of players somewhere else: async functions (guild id, user id) -> their worth.
        # Someone who has credits there isn't broke, so they can't restart.
        self.holdings_hooks: list = []
        # Extensions that keep their own per-player state and must be cleared by an economy reset too. Each is an
        # object with:
        #   reset_locks()            an async context manager, entered before self.lock (the extension's own locks)
        #   reset_preview(gid)       -> list of sentences for the panel's confirmation ("12 players' X go too")
        #   reset_rows(gid, now)     -> list of sentences for the result; runs inside the reset's transaction while
        #                            self.lock is held, so it must not take self.lock or commit
        #   reset_done(gid)          after the commit, still inside reset_locks(): bring in-memory state in line
        self.reset_hooks: list = []

    async def connect(self) -> None:
        # bignum.Connection adds the exact money functions; money_row turns big amounts (stored as text) into ints
        self.conn = await aiosqlite.connect(self.path, factory=bignum.Connection)
        self.conn.row_factory = bignum.money_row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        cur = await self.conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='balance_log'")
        new_balance_log = await cur.fetchone() is None
        await self._migrate_big_money()
        await self.conn.executescript(SCHEMA)
        await self.conn.commit()
        if new_balance_log:
            await self._rebuild_balance_history()
        await self._migrate_money_log()
        cur = await self.conn.execute("PRAGMA table_info(escrow)")
        if "bought_in" not in {r["name"] for r in await cur.fetchall()}:
            await self.conn.execute("ALTER TABLE escrow ADD COLUMN bought_in")
            await self.conn.commit()
        await self.conn.executescript(STATS_VIEWS)
        self.stats_conn = await self._open_stats()

    async def _open_stats(self) -> aiosqlite.Connection:
        """The connection the statistics read through. It sees everything `conn` has committed (WAL lets both work at the
        same time). A database in memory can't be opened twice, so that one shares `conn`."""
        if self.path == ":memory:":
            return self.conn
        conn = await aiosqlite.connect(self.path, factory=bignum.Connection)
        conn.row_factory = bignum.money_row
        await conn.executescript(STATS_VIEWS)      # temporary views: every connection needs its own
        await conn.execute("PRAGMA query_only=ON")
        return conn

    async def _migrate_big_money(self) -> None:
        """Databases made before credits could pass SQLite's 64-bit INTEGER limit: rebuilds every table with a money
        column typed INTEGER so the column has no type (SQLite then keeps huge amounts as exact text instead of turning
        them into an inexact REAL), and turns amounts that already became a REAL back into whole numbers. A copy of the
        database is made first, next to it (<name>.before-big-credits-<time>.db). Runs once; does nothing on a new
        database or one already converted."""
        todo = []
        for table, cols in MONEY_COLUMNS.items():
            cur = await self.conn.execute(f"PRAGMA table_info({table})")
            info = {r["name"]: (r["type"] or "").upper() for r in await cur.fetchall()}
            if any(info.get(c) not in (None, "") for c in cols):
                todo.append((table, [c for c in cols if c in info]))
        if not todo:
            return
        stem = self.path[:-3] if self.path.endswith(".db") else self.path
        backup = f"{stem}.before-big-credits-{time.strftime('%Y%m%d-%H%M%S')}.db"
        await self.conn.execute("VACUUM INTO ?", (backup,))
        log.info("Credits past the 64-bit limit: backed up the database to %s, converting %s",
                 backup, ", ".join(t for t, _ in todo))
        await self.conn.commit()
        await self.conn.execute("BEGIN IMMEDIATE")
        try:
            # the balance_log triggers name tables being rebuilt; SCHEMA creates them again (with exact sums)
            await self.conn.execute("DROP TRIGGER IF EXISTS balance_log_on_update")
            await self.conn.execute("DROP TRIGGER IF EXISTS balance_log_on_insert")
            fixed = 0
            for table, cols in todo:
                fixed += await self._untype_money(table, cols)
            await self.conn.commit()
        except Exception:
            await self.conn.rollback()
            raise
        log.info("Converted the money columns of %d table(s); %d amount(s) that had become inexact decimals are whole "
                 "numbers again.", len(todo), fixed)

    async def _untype_money(self, table: str, cols: list[str]) -> int:
        """Rebuilds `table` with `cols` untyped (same rows, indexes and ids). Returns how many REAL amounts it fixed."""
        import re
        cur = await self.conn.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,))
        sql = (await cur.fetchone())["sql"]
        cur = await self.conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='index' AND tbl_name=? AND sql IS NOT NULL", (table,))
        indexes = [r["sql"] for r in await cur.fetchall()]
        new = f"{table}__big_credits"
        new_sql = re.sub(rf"^CREATE TABLE\s+(IF NOT EXISTS\s+)?[\"`\[]?{table}[\"`\]]?", f"CREATE TABLE {new}", sql,
                         flags=re.I)
        for c in cols:
            new_sql, n = re.subn(rf"(\b{c}\s+)INTEGER\b\s*", r"\1", new_sql, flags=re.I)
            if not n:
                raise RuntimeError(f"couldn't find the type of {table}.{c} in {sql!r}")
        cur = await self.conn.execute(f"PRAGMA table_info({table})")
        names = [r["name"] for r in await cur.fetchall()]
        cur = await self.conn.execute(
            f"SELECT COUNT(*) AS n FROM {table} WHERE " + " OR ".join(f"typeof({c})='real'" for c in cols))
        fixed = (await cur.fetchone())["n"]
        await self.conn.execute(f"DROP TABLE IF EXISTS {new}")
        await self.conn.execute(new_sql)
        select = ", ".join(f"big_add({n}, 0)" if n in cols else n for n in names)   # big_add: a REAL as a whole number
        await self.conn.execute(f"INSERT INTO {new} ({', '.join(names)}) SELECT {select} FROM {table}")
        await self.conn.execute(f"DROP TABLE {table}")
        await self.conn.execute(f"ALTER TABLE {new} RENAME TO {table}")
        for ix in indexes:
            await self.conn.execute(ix)
        return fixed

    async def _migrate_money_log(self) -> None:
        """Adds money_log.other_id (payment recipient) to databases made before it existed, then fills it in for
        earlier payments from the bot's log files, where every /pay command is written down."""
        cur = await self.conn.execute("PRAGMA table_info(money_log)")
        if any(r["name"] == "other_id" for r in await cur.fetchall()):
            return
        await self.conn.execute("ALTER TABLE money_log ADD COLUMN other_id INTEGER")
        await self.conn.commit()
        try:
            found = await self._backfill_pay_recipients()
        except Exception:
            log.exception("Couldn't fill in recipients of earlier payments from the log files")
            return
        if found:
            log.info("Payment history: found the recipient of %d earlier payment(s) in the log files.", found)

    async def _backfill_pay_recipients(self) -> int:
        """Matches earlier 'pay' rows to '/pay user=<to> amount=<x> by <name> (<from>)' lines in the log files:
        same sender, same amount, logged at the same moment (allowing for the log's time zone)."""
        import datetime
        import glob
        import os
        import re
        from utils.economy import BetError, parse_amount

        cur = await self.conn.execute(
            "SELECT id, user_id, amount, ts FROM money_log WHERE kind='pay' AND other_id IS NULL")
        rows = await cur.fetchall()
        if not rows:
            return 0
        line_re = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\S*\s.*?/pay user=(\d+) amount=(\S+) by .*\((\d+)\)")
        entries = []   # (local time as if UTC, sender, recipient, raw amount)
        paths = [*glob.glob(os.path.join(config.LOG_DIR, "jaxcasino.log*")),
                 *glob.glob(os.path.join(config.LOG_DIR, "gamblebot.log*"))]   # the log's name before the rename
        for path in paths:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    if "/pay user=" not in line:
                        continue
                    m = line_re.match(line)
                    if m:
                        t = datetime.datetime.strptime(m[1], "%Y-%m-%d %H:%M:%S")
                        t = t.replace(tzinfo=datetime.timezone.utc).timestamp()
                        entries.append((t, int(m[4]), int(m[2]), m[3]))
        used = set()
        updates = []
        for r in rows:
            for i, (t, sender, to, raw) in enumerate(entries):
                if i in used or sender != r["user_id"]:
                    continue
                gap = t - r["ts"]          # a whole number of half hours apart = the log's time zone
                if abs(gap - round(gap / 1800) * 1800) > 5:
                    continue
                try:
                    amount = parse_amount(raw, r["amount"])
                except BetError:
                    continue
                if raw.strip().lower() in ("all", "max", "allin", "all-in", "half") or amount == r["amount"]:
                    used.add(i)
                    updates.append((to, r["id"]))
                    break
        if updates:
            await self.conn.executemany("UPDATE money_log SET other_id=? WHERE id=?", updates)
            await self.conn.commit()
        return len(updates)

    async def _rebuild_balance_history(self) -> None:
        """Runs once, when balance_log is first created: rebuilds each player's earlier balances by walking
        backwards from their current balance through game_log and money_log. It's approximate: credits
        received with /pay and admin give-all/remove-all were not logged per player before this."""
        cur = await self.conn.execute("SELECT guild_id, user_id, balance FROM users")
        users = await cur.fetchall()
        cur = await self.conn.execute(
            "SELECT guild_id, user_id, COALESCE(SUM(amount), 0) AS a FROM escrow GROUP BY guild_id, user_id")
        in_play = {(r["guild_id"], r["user_id"]): r["a"] for r in await cur.fetchall()}
        rows = []
        now = time.time()
        for u in users:
            gid, uid = u["guild_id"], u["user_id"]
            cur = await self.conn.execute(
                """SELECT ts, big_sub(payout, wagered) AS delta FROM game_log WHERE guild_id=? AND user_id=?
                   UNION ALL
                   SELECT ts, CASE WHEN kind='pay' THEN big_neg(amount) ELSE amount END FROM money_log
                   WHERE guild_id=? AND user_id=?
                   ORDER BY ts DESC""", (gid, uid, gid, uid))
            events = await cur.fetchall()
            if not events:
                continue
            balance = u["balance"] + in_play.get((gid, uid), 0)  # escrowed bets are refunded at startup
            points = [(now, balance, 0)]
            for e in events:
                points.append((e["ts"], balance, e["delta"]))
                balance -= e["delta"]
            points.append((events[-1]["ts"] - 1, balance, 0))  # the balance before the first recorded event
            rows += [(gid, uid, ts, bal, delta, "rebuilt") for ts, bal, delta in points[1:]]
        if rows:
            await self.conn.executemany(
                "INSERT INTO balance_log (guild_id, user_id, ts, balance, delta, source) VALUES (?, ?, ?, ?, ?, ?)",
                rows)
            await self.conn.commit()
        log.info("Created balance history: rebuilt %d point(s) for %d player(s) from earlier games.",
                 len(rows), len({(r[0], r[1]) for r in rows}))

    async def close(self) -> None:
        if self.stats_conn and self.stats_conn is not self.conn:
            await self.stats_conn.close()
        if self.conn:
            await self.conn.close()

    async def _money(self, guild_id: int, user_id: int | None, kind: str, amount: int,
                     other_id: int | None = None) -> None:
        """Records a non-game credit movement (other_id: the recipient of a payment). Call while holding the
        lock, before commit."""
        if amount:
            await self.conn.execute(
                "INSERT INTO money_log (guild_id, user_id, kind, amount, ts, other_id) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, user_id, kind, amount, time.time(), other_id),
            )

    async def _log_game(self, guild_id: int, user_id: int, game: str, wagered: int, payout: int) -> None:
        await self.conn.execute(
            "INSERT INTO game_log (guild_id, user_id, game, wagered, payout, ts) VALUES (?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, game, wagered, payout, time.time()),
        )

    async def _balance(self, guild_id: int, user_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT balance FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
        )
        return (await cur.fetchone())["balance"]

    async def _total(self, guild_id: int) -> int:
        cur = await self.conn.execute(
            "SELECT COALESCE(SUM(balance), 0) AS t FROM users WHERE guild_id=?", (guild_id,))
        return (await cur.fetchone())["t"]

    # ------------------------------------------------------------------ users
    async def _ensure(self, guild_id: int, user_id: int) -> None:
        await self.conn.execute(
            "INSERT OR IGNORE INTO users (guild_id, user_id, balance) VALUES (?, ?, ?)",
            (guild_id, user_id, config.STARTING_BALANCE),
        )

    async def get_balance(self, guild_id: int, user_id: int) -> int:
        async with self.lock:
            await self._ensure(guild_id, user_id)
            await self.conn.commit()
            cur = await self.conn.execute(
                "SELECT balance FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            return (await cur.fetchone())["balance"]

    async def get_user(self, guild_id: int, user_id: int) -> aiosqlite.Row:
        async with self.lock:
            await self._ensure(guild_id, user_id)
            await self.conn.commit()
            cur = await self.conn.execute(
                "SELECT * FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            return await cur.fetchone()

    async def add_balance(self, guild_id: int, user_id: int, amount: int, kind: str = "admin") -> int:
        """Adds (or subtracts, if negative) credits. Balance never goes below 0. Returns new balance."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            before = await self._balance(guild_id, user_id)
            await self.conn.execute(
                "UPDATE users SET balance = big_max(0, big_add(balance, ?)) WHERE guild_id=? AND user_id=?",
                (amount, guild_id, user_id),
            )
            after = await self._balance(guild_id, user_id)
            await self._money(guild_id, user_id, kind, after - before)
            await self.conn.commit()
            return after

    async def set_balance(self, guild_id: int, user_id: int, amount: int, kind: str = "admin") -> None:
        async with self.lock:
            await self._ensure(guild_id, user_id)
            before = await self._balance(guild_id, user_id)
            await self.conn.execute(
                "UPDATE users SET balance=? WHERE guild_id=? AND user_id=?",
                (max(0, amount), guild_id, user_id),
            )
            await self._money(guild_id, user_id, kind, max(0, amount) - before)
            await self.conn.commit()

    async def admin_edit(self, guild_id: int, user_id: int, action: str, amount: int,
                         note: str | None = None) -> tuple[int, int]:
        """A balance change from the admin panel: action 'set' (to exactly `amount`), 'add' or 'remove'. The
        balance never goes below 0. Logged in money_log (kind 'admin') and admin_log. Returns (before, after)."""
        _check_amount(amount)
        if action not in ("set", "add", "remove"):
            raise ValueError(f"invalid action: {action!r}")
        async with self.lock:
            await self._ensure(guild_id, user_id)
            before = await self._balance(guild_id, user_id)
            after = amount if action == "set" else before + amount if action == "add" else max(0, before - amount)
            await self.conn.execute("UPDATE users SET balance=? WHERE guild_id=? AND user_id=?",
                                    (after, guild_id, user_id))
            await self._money(guild_id, user_id, "admin", after - before)
            await self.conn.execute(
                """INSERT INTO admin_log (guild_id, user_id, action, amount, before, after, note, ts)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (guild_id, user_id, action, amount, before, after, note or None, time.time()))
            await self.conn.commit()
            return before, after

    async def in_play(self, guild_id: int) -> list[aiosqlite.Row]:
        """Who has credits in escrow in this server right now (open bets, poker buy-ins, table chips): user_id, amount."""
        cur = await self.conn.execute(
            """SELECT user_id, SUM(amount) AS amount FROM escrow WHERE guild_id=?
               GROUP BY user_id ORDER BY big_key(SUM(amount)) DESC""", (guild_id,))
        return await cur.fetchall()

    async def escrow_of(self, guild_id: int, user_id: int) -> int:
        """Everything one player has in escrow right now (open bets, poker buy-ins, table chips)."""
        cur = await self.conn.execute(
            "SELECT COALESCE(SUM(amount), 0) AS a FROM escrow WHERE guild_id=? AND user_id=?", (guild_id, user_id))
        return int((await cur.fetchone())["a"])

    async def reset_economy(self, guild_id: int, note: str = "Economy reset") -> dict:
        """The admin panel's economy reset: every player in the server gets exactly the starting balance, in one
        transaction, and its time is kept in the 'economy_reset' setting. Each changed balance is logged like a panel edit (money_log kind 'admin', admin_log action 'set'
        with `note`); balance_log fills itself through its trigger. The reset_hooks clear their per-player state
        in the same transaction. Refused while credits are in escrow, because the
        game holding them would pay out on top of the reset balance when it ends: returns {"in_play": rows} then.
        Otherwise returns {"players", "changed", "starting_balance", "before", "after", "also"} (before/after:
        credits held; also: the hooks' sentences on what else was cleared)."""
        start = config.STARTING_BALANCE
        hooks = list(self.reset_hooks)
        async with contextlib.AsyncExitStack() as stack:
            for h in hooks:
                await stack.enter_async_context(h.reset_locks())
            async with self.lock:
                busy = await self.in_play(guild_id)
                if busy:
                    return {"in_play": busy}
                cur = await self.conn.execute("SELECT user_id, balance FROM users WHERE guild_id=?", (guild_id,))
                rows = await cur.fetchall()
                changed = [r for r in rows if r["balance"] != start]
                now = time.time()
                also: list[str] = []
                try:
                    await self.conn.execute("UPDATE users SET balance=? WHERE guild_id=? AND balance!=?",
                                            (start, guild_id, start))
                    await self.conn.executemany(
                        """INSERT INTO money_log (guild_id, user_id, kind, amount, ts, other_id)
                           VALUES (?, ?, 'admin', ?, ?, NULL)""",
                        [(guild_id, r["user_id"], start - r["balance"], now) for r in changed])
                    await self.conn.executemany(
                        """INSERT INTO admin_log (guild_id, user_id, action, amount, before, after, note, ts)
                           VALUES (?, ?, 'set', ?, ?, ?, ?, ?)""",
                        [(guild_id, r["user_id"], start, r["balance"], start, note, now) for r in changed])
                    for h in hooks:
                        also += await h.reset_rows(guild_id, now)
                    # when it happened, also when no balance changed (the panel's "wagered since reset" starts here)
                    await self.conn.execute("INSERT OR REPLACE INTO settings (guild_id, key, value) VALUES (?, ?, ?)",
                                            (guild_id, "economy_reset", json.dumps(now)))
                    await self.conn.commit()
                except Exception:
                    await self.conn.rollback()
                    raise
            for h in hooks:
                try:
                    await h.reset_done(guild_id)
                except Exception:
                    log.exception("Economy reset: %r couldn't update its state after the reset", h)
        return {"players": len(rows), "changed": len(changed), "starting_balance": start,
                "before": sum(r["balance"] for r in rows), "after": start * len(rows), "also": also}

    async def try_debit(self, guild_id: int, user_id: int, amount: int) -> bool:
        """Atomically removes `amount` if the user can afford it."""
        _check_amount(amount)
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (amount, guild_id, user_id, amount),
            )
            await self.conn.commit()
            return cur.rowcount == 1

    async def take_stake(self, guild_id: int, user_id: int, amount: int, game: str) -> int | None:
        """Takes a bet and puts it on hold (escrow) in one transaction. Returns the escrow id, or None if the player
        can't afford it."""
        _check_amount(amount)
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (amount, guild_id, user_id, amount))
            if cur.rowcount != 1:
                await self.conn.commit()
                return None
            cur = await self.conn.execute(
                "INSERT INTO escrow (guild_id, user_id, amount, game, created, bought_in) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, user_id, amount, game, time.time(), amount))
            await self.conn.commit()
            return cur.lastrowid

    async def raise_stake(self, escrow_id: int, guild_id: int, user_id: int, extra: int) -> bool:
        """Takes `extra` credits more for a running game and adds them to its hold, in one transaction. False if the
        player can't afford it."""
        _check_amount(extra)
        async with self.lock:
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (extra, guild_id, user_id, extra))
            if cur.rowcount != 1:
                await self.conn.commit()
                return False
            await self.conn.execute("UPDATE escrow SET amount = big_add(amount, ?) WHERE id=?", (extra, escrow_id))
            await self.conn.commit()
            return True

    async def transfer(self, guild_id: int, from_id: int, to_id: int, amount: int) -> tuple[str, float]:
        """/pay. Returns (status, when they can pay this person again): "ok", "poor" (can't afford it) or "wait"
        (they paid this same person less than PAY_COOLDOWN ago)."""
        _check_amount(amount)
        async with self.lock:   # checked and paid under one lock, so two quick /pays can't both get through
            if config.PAY_COOLDOWN:
                now = time.time()
                cur = await self.conn.execute(
                    "SELECT MAX(ts) AS t FROM money_log WHERE guild_id=? AND user_id=? AND other_id=? AND kind='pay' "
                    "AND ts>?", (guild_id, from_id, to_id, now - config.PAY_COOLDOWN))
                last = (await cur.fetchone())["t"]
                if last:
                    return "wait", last + config.PAY_COOLDOWN
            await self._ensure(guild_id, from_id)
            await self._ensure(guild_id, to_id)
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (amount, guild_id, from_id, amount),
            )
            if cur.rowcount != 1:
                await self.conn.rollback()
                return "poor", 0
            await self.conn.execute(
                "UPDATE users SET balance = big_add(balance, ?) WHERE guild_id=? AND user_id=?",
                (amount, guild_id, to_id),
            )
            await self._money(guild_id, from_id, "pay", amount, other_id=to_id)
            await self.conn.commit()
            return "ok", time.time() + config.PAY_COOLDOWN

    async def bulk_add(self, guild_id: int, user_ids: list[int], amount: int) -> None:
        """Adds `amount` to every user (negative amounts remove, never below 0)."""
        async with self.lock:
            await self.conn.executemany(
                "INSERT OR IGNORE INTO users (guild_id, user_id, balance) VALUES (?, ?, ?)",
                [(guild_id, uid, config.STARTING_BALANCE) for uid in user_ids],
            )
            before = await self._total(guild_id)
            await self.conn.executemany(
                "UPDATE users SET balance = big_max(0, big_add(balance, ?)) WHERE guild_id=? AND user_id=?",
                [(amount, guild_id, uid) for uid in user_ids],
            )
            await self._money(guild_id, None, "admin", await self._total(guild_id) - before)
            await self.conn.commit()

    async def claim_daily(self, guild_id: int, user_id: int) -> tuple[bool, float, int]:
        """Returns (claimed, next_claim_timestamp, new_balance)."""
        now = time.time()
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "SELECT last_daily, balance FROM users WHERE guild_id=? AND user_id=?",
                (guild_id, user_id),
            )
            row = await cur.fetchone()
            next_at = row["last_daily"] + config.DAILY_COOLDOWN
            if now < next_at:
                await self.conn.commit()
                return False, next_at, row["balance"]
            await self.conn.execute(
                "UPDATE users SET balance = big_add(balance, ?), last_daily=? WHERE guild_id=? AND user_id=?",
                (config.DAILY_AMOUNT, now, guild_id, user_id),
            )
            await self._money(guild_id, user_id, "claim", config.DAILY_AMOUNT)
            await self.conn.commit()
            return True, now + config.DAILY_COOLDOWN, row["balance"] + config.DAILY_AMOUNT

    async def restart(self, guild_id: int, user_id: int, grant: bool) -> tuple[str, int, float]:
        """Checks (and with grant=True, performs) a restart for a broke player.
        Returns (status, balance, blocked_until). status is one of:
        "ok" (eligible / granted), "not_broke", "in_game" (credits still in an unfinished game),
        "paid" (sent credits with /pay recently; blocked_until says when that expires),
        "lost_to_player" (had a restart recently and lost credits to another player since; same), "elsewhere"
        (credits kept outside the balance, see holdings_hooks)."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            balance = await self._balance(guild_id, user_id)
            if balance >= config.MIN_BET:
                await self.conn.commit()
                return "not_broke", balance, 0
            cur = await self.conn.execute(
                "SELECT COUNT(*) AS n FROM escrow WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            if (await cur.fetchone())["n"]:
                await self.conn.commit()
                return "in_game", balance, 0
            last_pay = None
            if config.RESTART_PAY_BLOCK > 0:  # 0 = paying someone never locks restarts
                cur = await self.conn.execute(
                    "SELECT MAX(ts) AS t FROM money_log WHERE guild_id=? AND user_id=? AND kind='pay' AND ts>=?",
                    (guild_id, user_id, time.time() - config.RESTART_PAY_BLOCK))
                last_pay = (await cur.fetchone())["t"]
            if last_pay:
                await self.conn.commit()
                return "paid", balance, last_pay + config.RESTART_PAY_BLOCK
            # Losing to a friend in a duel or at a poker table moves credits just like /pay: without this, two friends
            # could turn restart after restart into credits.
            wait = max(config.RESTART_PAY_BLOCK, config.PAY_COOLDOWN)
            if wait > 0:
                cur = await self.conn.execute(
                    """SELECT MAX(m.ts) AS t FROM money_log m
                       WHERE m.guild_id=? AND m.user_id=? AND m.kind='restart' AND m.ts>=? AND EXISTS
                           (SELECT 1 FROM game_log g WHERE g.guild_id=m.guild_id AND g.user_id=m.user_id AND g.ts>=m.ts
                            AND g.game IN ('duel', 'poker') AND big_cmp(g.payout, g.wagered) < 0)""",
                    (guild_id, user_id, time.time() - wait))
                last = (await cur.fetchone())["t"]
                if last:
                    await self.conn.commit()
                    return "lost_to_player", balance, last + wait
            for hook in self.holdings_hooks:
                if await hook(guild_id, user_id) >= config.MIN_BET:
                    await self.conn.commit()
                    return "elsewhere", balance, 0
            if grant:
                await self.conn.execute(
                    "UPDATE users SET balance = big_add(balance, ?) WHERE guild_id=? AND user_id=?",
                    (config.RESTART_AMOUNT, guild_id, user_id))
                await self._money(guild_id, user_id, "restart", config.RESTART_AMOUNT)
                balance += config.RESTART_AMOUNT
            await self.conn.commit()
            return "ok", balance, 0

    async def record_game(self, guild_id: int, user_id: int, wagered: int, payout: int,
                          game: str = "other") -> None:
        async with self.lock:
            await self._ensure(guild_id, user_id)
            await self._count_game(guild_id, user_id, wagered, payout, game)
            await self.conn.commit()

    async def _count_game(self, guild_id: int, user_id: int, wagered: int, payout: int, game: str) -> None:
        """A finished game in the player's totals and the game history. Call while holding the lock, before commit."""
        await self.conn.execute(
            """UPDATE users SET games_played = games_played + 1, wins = wins + ?, losses = losses + ?,
               total_wagered = big_add(total_wagered, ?), total_won = big_add(total_won, ?),
               biggest_win = big_max(biggest_win, ?)
               WHERE guild_id=? AND user_id=?""",
            (int(payout > wagered), int(payout < wagered), wagered, payout, max(0, payout - wagered), guild_id, user_id))
        await self._log_game(guild_id, user_id, game, wagered, payout)

    async def leaderboard(self, guild_id: int, limit: int = 10) -> list[aiosqlite.Row]:
        """The richest players, without the ones an admin hid from the leaderboard (admin panel, player page)."""
        cur = await self.conn.execute(
            f"SELECT user_id, balance FROM users WHERE guild_id=? AND {NOT_HIDDEN} "
            "ORDER BY big_key(balance) DESC LIMIT ?",
            (guild_id, guild_id, limit),
        )
        return await cur.fetchall()

    async def leaderboard_hidden(self, guild_id: int) -> set[int]:
        return {int(u) for u in await self.get_setting(guild_id, LEADERBOARD_HIDDEN, [])}

    async def set_leaderboard_hidden(self, guild_id: int, user_id: int, hidden: bool) -> None:
        """Hides a player from /leaderboard (and /serverstats' richest player), or shows them again."""
        def change(value: list) -> list:
            users = {int(u) for u in value} - {int(user_id)}
            return sorted(str(u) for u in (users | {int(user_id)} if hidden else users))
        await self.update_setting(guild_id, LEADERBOARD_HIDDEN, change, [])

    async def stats_excluded(self, guild_id: int) -> set[int]:
        return {int(u) for u in await self.get_setting(guild_id, STATS_EXCLUDED, [])}

    async def set_stats_excluded(self, guild_id: int, user_id: int, excluded: bool) -> None:
        """Leaves a player out of /serverstats and the admin panel's stats, or counts them again."""
        def change(value: list) -> list:
            users = {int(u) for u in value} - {int(user_id)}
            return sorted(str(u) for u in (users | {int(user_id)} if excluded else users))
        await self.update_setting(guild_id, STATS_EXCLUDED, change, [])

    async def stats_reset_at(self, guild_id: int, user_id: int) -> float | None:
        """When the player last reset their stats, or None if they never did."""
        cur = await self.conn.execute("SELECT ts FROM stats_resets WHERE guild_id=? AND user_id=?",
                                      (guild_id, user_id))
        row = await cur.fetchone()
        return row["ts"] if row else None

    async def reset_stats(self, guild_id: int, user_id: int) -> float:
        """Starts a player's own stats over: games, wins, losses, wagered, won and biggest win go to 0, their best
        winstreaks are removed, and /stats and the admin panel's player page count only what happens from now on.
        Their balance, time played, payments, the game history (game_log, which the server's stats use) and
        balance_log are untouched. Returns the time of the reset."""
        now = time.time()
        async with self.lock:
            try:
                await self.conn.execute(
                    """UPDATE users SET games_played=0, wins=0, losses=0, total_wagered=0, total_won=0, biggest_win=0
                       WHERE guild_id=? AND user_id=?""", (guild_id, user_id))
                await self.conn.execute("DELETE FROM streaks WHERE guild_id=? AND user_id=?", (guild_id, user_id))
                await self.conn.execute(
                    """INSERT INTO stats_resets (guild_id, user_id, ts) VALUES (?, ?, ?)
                       ON CONFLICT (guild_id, user_id) DO UPDATE SET ts=excluded.ts""", (guild_id, user_id, now))
                await self.conn.commit()
            except Exception:
                await self.conn.rollback()
                raise
        return now

    # ------------------------------------------------------------------- shop
    async def spend(self, guild_id: int, user_id: int, amount: int, kind: str = "shop") -> bool:
        """Atomically removes `amount` for a purchase if the user can afford it, and logs it."""
        _check_amount(amount)
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (amount, guild_id, user_id, amount),
            )
            if cur.rowcount != 1:
                await self.conn.commit()
                return False
            await self._money(guild_id, user_id, kind, -amount)
            await self.conn.commit()
            return True

    async def buy_chicken(self, guild_id: int, user_id: int, price: int) -> str:
        """Returns "ok", "owned" (already has a chicken) or "poor" (can't afford it)."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "SELECT 1 FROM chickens WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            if await cur.fetchone():
                await self.conn.commit()
                return "owned"
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (price, guild_id, user_id, price),
            )
            if cur.rowcount != 1:
                await self.conn.commit()
                return "poor"
            await self.conn.execute(
                "INSERT INTO chickens (guild_id, user_id, wins, born) VALUES (?, ?, 0, ?)",
                (guild_id, user_id, time.time()),
            )
            await self._money(guild_id, user_id, "shop", -price)
            await self.conn.commit()
            return "ok"

    async def get_chicken(self, guild_id: int, user_id: int) -> aiosqlite.Row | None:
        cur = await self.conn.execute(
            "SELECT * FROM chickens WHERE guild_id=? AND user_id=?", (guild_id, user_id))
        return await cur.fetchone()

    async def chicken_won(self, guild_id: int, user_id: int) -> int:
        """Adds a win to the player's chicken. Returns its new win count."""
        async with self.lock:
            await self.conn.execute(
                "UPDATE chickens SET wins = wins + 1 WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            await self.conn.commit()
            cur = await self.conn.execute(
                "SELECT wins FROM chickens WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            row = await cur.fetchone()
            return row["wins"] if row else 0

    async def kill_chicken(self, guild_id: int, user_id: int) -> None:
        async with self.lock:
            await self.conn.execute("DELETE FROM chickens WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            await self.conn.commit()

    async def add_shop_job(self, guild_id: int, kind: str, due: float, target_id: int | None,
                           buyer_id: int, cost: int) -> int:
        async with self.lock:
            cur = await self.conn.execute(
                "INSERT INTO shop_jobs (guild_id, kind, due, target_id, buyer_id, cost) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, kind, due, target_id, buyer_id, cost),
            )
            await self.conn.commit()
            return cur.lastrowid

    async def update_shop_job(self, job_id: int, due: float) -> None:
        async with self.lock:
            await self.conn.execute("UPDATE shop_jobs SET due=? WHERE id=?", (due, job_id))
            await self.conn.commit()

    async def delete_shop_job(self, job_id: int) -> bool:
        """Returns False if the job was already gone (so it is only ever run once)."""
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM shop_jobs WHERE id=?", (job_id,))
            await self.conn.commit()
            return cur.rowcount == 1

    async def shop_jobs(self) -> list[aiosqlite.Row]:
        cur = await self.conn.execute("SELECT * FROM shop_jobs ORDER BY due")
        return await cur.fetchall()

    # ----------------------------------------------------------------- escrow
    async def open_escrow(self, guild_id: int, user_id: int, amount: int, game: str) -> int:
        async with self.lock:
            cur = await self.conn.execute(
                "INSERT INTO escrow (guild_id, user_id, amount, game, created, bought_in) VALUES (?, ?, ?, ?, ?, ?)",
                (guild_id, user_id, amount, game, time.time(), amount),
            )
            await self.conn.commit()
            return cur.lastrowid

    async def update_escrow(self, escrow_id: int, amount: int) -> None:
        async with self.lock:
            await self.conn.execute("UPDATE escrow SET amount=? WHERE id=?", (amount, escrow_id))
            await self.conn.commit()

    async def close_escrow(self, escrow_id: int) -> None:
        async with self.lock:
            await self.conn.execute("DELETE FROM escrow WHERE id=?", (escrow_id,))
            await self.conn.commit()

    async def settle_escrow(self, escrow_id: int, guild_id: int, user_id: int, payout: int) -> int:
        """Closes an escrow and pays out `payout` in one transaction. Returns the new balance."""
        async with self.lock:
            await self._ensure(guild_id, user_id)
            await self.conn.execute("DELETE FROM escrow WHERE id=?", (escrow_id,))
            if payout:
                await self.conn.execute(
                    "UPDATE users SET balance = big_add(balance, ?) WHERE guild_id=? AND user_id=?",
                    (payout, guild_id, user_id),
                )
            await self.conn.commit()
            cur = await self.conn.execute(
                "SELECT balance FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)
            )
            return (await cur.fetchone())["balance"]

    async def refund_all_escrow(self) -> list[aiosqlite.Row]:
        """Refunds bets from games that were interrupted (bot restart). Returns the refunded rows. A poker stack that
        isn't the buy-in any more was won or lost from other players, so that game counts in the statistics."""
        async with self.lock:
            cur = await self.conn.execute("SELECT * FROM escrow")
            rows = await cur.fetchall()
            for r in rows:
                await self._ensure(r["guild_id"], r["user_id"])
                await self.conn.execute(
                    "UPDATE users SET balance = big_add(balance, ?) WHERE guild_id=? AND user_id=?",
                    (r["amount"], r["guild_id"], r["user_id"]),
                )
                if r["game"] == "poker" and r["bought_in"] and r["amount"] != r["bought_in"]:
                    await self._count_game(r["guild_id"], r["user_id"], r["bought_in"], r["amount"], "poker")
            await self.conn.execute("DELETE FROM escrow")
            await self.conn.commit()
            return rows

    # --------------------------------------------------------------- settings
    # ------------------------------------------------------------------- crux
    async def crux_until(self, guild_id: int, user_id: int) -> float | None:
        """When the player's crux ends, or None if they don't have one (an ended crux is cleared here)."""
        cur = await self.conn.execute("SELECT until FROM crux WHERE guild_id=? AND user_id=?", (guild_id, user_id))
        row = await cur.fetchone()
        if row is None:
            return None
        if row["until"] > time.time():
            return row["until"]
        async with self.lock:
            await self.conn.execute("DELETE FROM crux WHERE guild_id=? AND user_id=? AND until<=?",
                                    (guild_id, user_id, time.time()))
            await self.conn.commit()
        return None

    async def set_crux(self, guild_id: int, user_id: int, until: float, shorten: bool = False) -> float:
        """Starts a crux, or changes the running one: only to a later end, unless `shorten` (an admin). Returns when it
        ends."""
        now = time.time()
        async with self.lock:
            await self.conn.execute("DELETE FROM crux WHERE guild_id=? AND user_id=? AND until<=?", (guild_id, user_id, now))
            await self.conn.execute(
                """INSERT INTO crux (guild_id, user_id, until, started) VALUES (?, ?, ?, ?)
                   ON CONFLICT (guild_id, user_id) DO UPDATE SET
                       until = CASE WHEN ? THEN excluded.until ELSE MAX(crux.until, excluded.until) END""",
                (guild_id, user_id, until, now, int(shorten)))
            cur = await self.conn.execute("SELECT until FROM crux WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            until = (await cur.fetchone())["until"]
            await self.conn.commit()
            return until

    async def remove_crux(self, guild_id: int, user_id: int) -> bool:
        """Ends a crux early. Returns whether there was one running."""
        async with self.lock:
            cur = await self.conn.execute("DELETE FROM crux WHERE guild_id=? AND user_id=? AND until>?",
                                          (guild_id, user_id, time.time()))
            await self.conn.execute("DELETE FROM crux WHERE guild_id=? AND user_id=?", (guild_id, user_id))
            await self.conn.commit()
            return cur.rowcount > 0

    async def cruxes(self, guild_id: int) -> dict[int, tuple[float, float]]:
        """Every running crux in the server: user id -> (started, until)."""
        cur = await self.conn.execute("SELECT user_id, started, until FROM crux WHERE guild_id=? AND until>?",
                                      (guild_id, time.time()))
        return {r["user_id"]: (r["started"], r["until"]) for r in await cur.fetchall()}

    # ---------------------------------------------------------------- streaks
    async def record_streak(self, guild_id: int, user_id: int, game: str, streak: int) -> None:
        """Keeps the player's longest winstreak in this game (only a new record is written)."""
        if streak <= 0:
            return
        async with self.lock:
            await self.conn.execute(
                """INSERT INTO streaks (guild_id, user_id, game, best, ts) VALUES (?, ?, ?, ?, ?)
                   ON CONFLICT (guild_id, user_id, game) DO UPDATE SET best=excluded.best, ts=excluded.ts
                   WHERE excluded.best > streaks.best""",
                (guild_id, user_id, game, streak, time.time()))
            await self.conn.commit()

    async def best_streaks(self, guild_id: int, user_id: int) -> dict[str, int]:
        """The player's longest winstreak per game."""
        cur = await self.conn.execute("SELECT game, best FROM streaks WHERE guild_id=? AND user_id=?",
                                      (guild_id, user_id))
        return {r["game"]: r["best"] for r in await cur.fetchall()}

    async def top_streak(self, guild_id: int, since: float = 0) -> dict | None:
        """The longest winstreak in the server reached since `since`: user_id, game, best, ts."""
        cur = await self.conn.execute(
            "SELECT user_id, game, best, ts FROM streaks WHERE guild_id=? AND ts>=? ORDER BY best DESC, ts LIMIT 1",
            (guild_id, since))
        row = await cur.fetchone()
        return dict(row) if row else None

    # ---------------------------------------------------------------- website logins
    async def web_login_add(self, token_hash: str, user_id: int, username: str, expires: float) -> None:
        async with self.lock:
            await self.conn.execute("DELETE FROM web_logins WHERE expires<?", (time.time(),))
            await self.conn.execute(
                "INSERT INTO web_logins (token_hash, user_id, username, created, expires) VALUES (?, ?, ?, ?, ?)",
                (token_hash, user_id, username, time.time(), expires))
            await self.conn.commit()

    async def web_login_get(self, token_hash: str) -> tuple[int, str] | None:
        """(user id, name) of a website login that hasn't expired, or None."""
        cur = await self.conn.execute("SELECT user_id, username FROM web_logins WHERE token_hash=? AND expires>?",
                                      (token_hash, time.time()))
        row = await cur.fetchone()
        return (row["user_id"], row["username"]) if row else None

    async def web_login_delete(self, token_hash: str) -> None:
        async with self.lock:
            await self.conn.execute("DELETE FROM web_logins WHERE token_hash=?", (token_hash,))
            await self.conn.commit()

    async def get_setting(self, guild_id: int, key: str, default: Any = None) -> Any:
        cur = await self.conn.execute(
            "SELECT value FROM settings WHERE guild_id=? AND key=?", (guild_id, key)
        )
        row = await cur.fetchone()
        return json.loads(row["value"]) if row else default

    async def set_setting(self, guild_id: int, key: str, value: Any) -> None:
        async with self.lock:
            await self.conn.execute(
                "INSERT OR REPLACE INTO settings (guild_id, key, value) VALUES (?, ?, ?)",
                (guild_id, key, json.dumps(value)),
            )
            await self.conn.commit()

    async def update_setting(self, guild_id: int, key: str, change, default: Any = None) -> Any:
        """Changes a setting in one step: change(the value now) -> the new value. Two changes at the same moment both
        count. Returns the new value."""
        async with self.lock:
            value = change(await self.get_setting(guild_id, key, default))
            await self.conn.execute("INSERT OR REPLACE INTO settings (guild_id, key, value) VALUES (?, ?, ?)",
                                    (guild_id, key, json.dumps(value)))
            await self.conn.commit()
            return value

    # ---------------------------------------------------------------- lottery
    async def lottery_state(self, guild_id: int) -> aiosqlite.Row:
        async with self.lock:
            await self.conn.execute(
                "INSERT OR IGNORE INTO lottery (guild_id, pot, draw_at) VALUES (?, 0, ?)",
                (guild_id, time.time() + config.LOTTERY_INTERVAL),
            )
            await self.conn.commit()
            cur = await self.conn.execute("SELECT * FROM lottery WHERE guild_id=?", (guild_id,))
            return await cur.fetchone()

    async def buy_tickets(self, guild_id: int, user_id: int, count: int, price: int, channel_id: int) -> bool:
        cost = count * price
        await self.lottery_state(guild_id)
        async with self.lock:
            await self._ensure(guild_id, user_id)
            cur = await self.conn.execute(
                "UPDATE users SET balance = big_sub(balance, ?) WHERE guild_id=? AND user_id=? AND big_cmp(balance, ?) >= 0",
                (cost, guild_id, user_id, cost),
            )
            if cur.rowcount != 1:
                await self.conn.rollback()
                return False
            await self.conn.execute(
                """INSERT INTO lottery_tickets (guild_id, user_id, tickets) VALUES (?, ?, ?)
                   ON CONFLICT(guild_id, user_id) DO UPDATE SET tickets = tickets + excluded.tickets""",
                (guild_id, user_id, count),
            )
            await self.conn.execute(
                "UPDATE lottery SET pot = big_add(pot, ?), channel_id=? WHERE guild_id=?",
                (cost, channel_id, guild_id),
            )
            await self._log_game(guild_id, user_id, "lottery", cost, 0)
            await self.conn.commit()
            return True

    async def lottery_tickets(self, guild_id: int) -> list[aiosqlite.Row]:
        cur = await self.conn.execute(
            "SELECT user_id, tickets FROM lottery_tickets WHERE guild_id=? AND tickets > 0", (guild_id,)
        )
        return await cur.fetchall()

    async def due_lotteries(self) -> list[aiosqlite.Row]:
        cur = await self.conn.execute("SELECT * FROM lottery WHERE draw_at <= ?", (time.time(),))
        return await cur.fetchall()

    async def draw_lottery(self, guild_id: int, bonus: int, choose, due_only: bool = False) -> dict | None:
        """Draws the lottery in one transaction, so a ticket bought at that very moment is either in this round or in
        the next, and one round is never drawn twice. choose(user ids, their tickets) picks the winner, who gets the
        ticket pot plus the bank's bonus. Then the tickets are cleared and the next draw is scheduled.
        Returns {"winner", "pot", "mine", "total"} (winner None: no tickets were sold), or None when `due_only` and the
        round isn't due (any more)."""
        now = time.time()
        async with self.lock:
            await self.conn.execute("INSERT OR IGNORE INTO lottery (guild_id, pot, draw_at) VALUES (?, 0, ?)",
                                    (guild_id, now + config.LOTTERY_INTERVAL))
            cur = await self.conn.execute("SELECT pot, draw_at FROM lottery WHERE guild_id=?", (guild_id,))
            state = await cur.fetchone()
            if due_only and state["draw_at"] > now:
                await self.conn.commit()
                return None
            tickets = await self.lottery_tickets(guild_id)
            result = {"winner": None, "pot": state["pot"], "mine": 0, "total": sum(r["tickets"] for r in tickets)}
            if tickets:
                winner = choose([r["user_id"] for r in tickets], [r["tickets"] for r in tickets])
                result |= {"winner": winner, "mine": next(r["tickets"] for r in tickets if r["user_id"] == winner)}
                await self._ensure(guild_id, winner)
                prize = state["pot"] + bonus         # the bonus comes from the house
                await self.conn.execute(
                    "UPDATE users SET balance = big_add(balance, ?) WHERE guild_id=? AND user_id=?",
                    (prize, guild_id, winner))
                await self._log_game(guild_id, winner, "lottery", 0, prize)
                await self.conn.execute("DELETE FROM lottery_tickets WHERE guild_id=?", (guild_id,))
                await self.conn.execute("UPDATE lottery SET pot=0 WHERE guild_id=?", (guild_id,))
            await self.conn.execute("UPDATE lottery SET draw_at=? WHERE guild_id=?",
                                    (now + config.LOTTERY_INTERVAL, guild_id))
            await self.conn.commit()
            return result

    async def lottery_totals(self, guild_id: int, user_id: int, since: float = 0) -> dict:
        """One player's lottery since `since`. The lottery is only in the game history, not in the player's totals."""
        cur = await self.stats_conn.execute(
            """SELECT COALESCE(SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END), 0) AS games,
                      COALESCE(SUM(wagered), 0) AS wagered, COALESCE(SUM(payout), 0) AS paid
               FROM game_log WHERE guild_id=? AND user_id=? AND game='lottery' AND ts>=?""", (guild_id, user_id, since))
        out = dict(await cur.fetchone())
        cur = await self.stats_conn.execute(
            """SELECT payout FROM game_log WHERE guild_id=? AND user_id=? AND game='lottery' AND ts>=?
               ORDER BY big_key(payout) DESC LIMIT 1""", (guild_id, user_id, since))
        best = await cur.fetchone()
        return out | {"best": best["payout"] if best else 0}

    async def lost_bets(self, guild_id: int, user_id: int, since: float) -> list[float]:
        """When the player lost a whole bet, oldest first."""
        cur = await self.stats_conn.execute(
            "SELECT ts FROM game_log WHERE guild_id=? AND user_id=? AND ts>=? AND payout=0 ORDER BY ts",
            (guild_id, user_id, since))
        return [r["ts"] for r in await cur.fetchall()]

    # ------------------------------------------------------------------ stats
    async def balance_history(self, guild_id: int, user_id: int, since: float) -> tuple[int | None, list]:
        """The balance just before `since` (None if there's no earlier record) and every logged balance from
        `since` on, oldest first, as (ts, balance, delta, source) rows."""
        cur = await self.stats_conn.execute(
            """SELECT balance FROM balance_log WHERE guild_id=? AND user_id=? AND ts < ?
               ORDER BY ts DESC, id DESC LIMIT 1""", (guild_id, user_id, since))
        before = await cur.fetchone()
        cur = await self.stats_conn.execute(
            """SELECT ts, balance, delta, source FROM balance_log WHERE guild_id=? AND user_id=? AND ts >= ?
               ORDER BY ts, id""", (guild_id, user_id, since))
        return (before["balance"] if before else None), await cur.fetchall()

    async def circulation_history(self, guild_id: int, since: float = 0, buckets: int = 400,
                                  until: float | None = None) -> list:
        """Total credits held by all players over time, as (ts, total) points, oldest first. Built from
        balance_log; players who have no logged balance at all (untouched since before it existed) are counted
        at their current balance the whole time. Thinned to about `buckets` time slots, keeping each slot's
        lowest and highest total so peaks and dips survive. With `until`, it stops there, and the line runs on to it."""
        held, unlogged = await self.balances_at(guild_id, since)
        rows = await self.stats_conn.execute_fetchall(
            "SELECT ts, user_id, balance FROM counted_balance_log WHERE guild_id=? AND ts >= ? AND ts < ? "
            "ORDER BY ts, id", (guild_id, since, until if until is not None else float("inf")))
        # in a thread: a long history takes a while to add up, and the games shouldn't wait for it
        return await asyncio.to_thread(self._circulation, held, sum(unlogged), rows, since, buckets, until)

    async def balances_at(self, guild_id: int, ts: float) -> tuple[dict[int, int], list[int]]:
        """What every player that counts in the stats had just before `ts`: ({user id: balance}, balances now of the
        players without any logged balance). A player whose first logged balance came later is in neither."""
        rows = await self.stats_conn.execute_fetchall(
            """SELECT user_id, (SELECT b.balance FROM balance_log b
                                WHERE b.guild_id=u.guild_id AND b.user_id=u.user_id AND b.ts < ?
                                ORDER BY b.ts DESC, b.id DESC LIMIT 1) AS balance
               FROM counted_users u WHERE guild_id=?""", (ts, guild_id))
        unlogged = await self.stats_conn.execute_fetchall(
            """SELECT balance FROM counted_users u WHERE guild_id=? AND NOT EXISTS
                   (SELECT 1 FROM balance_log b WHERE b.guild_id=u.guild_id AND b.user_id=u.user_id)""", (guild_id,))
        return ({r["user_id"]: r["balance"] for r in rows if r["balance"] is not None},
                [r["balance"] for r in unlogged])

    @staticmethod
    def _circulation(held: dict[int, int], unlogged: int, rows, since: float, buckets: int,
                     until: float | None) -> list:
        total = sum(held.values()) + unlogged
        raw = [(since, total)] if since and held else []
        for r in rows:
            total += r["balance"] - held.get(r["user_id"], 0)
            held[r["user_id"]] = r["balance"]
            raw.append((r["ts"], total))
        if until is not None and raw:
            raw.append((until, total))
        if len(raw) <= buckets * 2:
            return raw
        t0, t1 = raw[0][0], raw[-1][0]
        width = (t1 - t0) / buckets or 1
        out, slot = [], []
        for pt in raw + [None]:
            if slot and (pt is None or int((pt[0] - t0) / width) != int((slot[0][0] - t0) / width)):
                lo, hi = min(slot, key=lambda x: x[1]), max(slot, key=lambda x: x[1])
                keep = sorted({lo, hi, slot[-1], *([] if out else slot[:1])}, key=lambda x: x[0])
                out += keep
                slot = []
            if pt is not None:
                slot.append(pt)
        return out

    async def player_stats(self, guild_id: int, user_id: int, since: float = 0) -> dict:
        """One player's games and other credit movements since `since` (0 = all time), but never from before their
        last stats reset."""
        since = max(since, await self.stats_reset_at(guild_id, user_id) or 0)
        args = (guild_id, user_id, since)
        cur = await self.stats_conn.execute(
            """SELECT COALESCE(SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END),0) AS games,
                      COALESCE(SUM(CASE WHEN wagered>0 AND big_cmp(payout, wagered)>0 THEN 1 ELSE 0 END),0) AS wins,
                      COALESCE(SUM(wagered),0) AS wagered, COALESCE(SUM(payout),0) AS paid
               FROM game_log WHERE guild_id=? AND user_id=? AND ts>=?""", args)
        totals = dict(await cur.fetchone())
        cur = await self.stats_conn.execute(
            """SELECT game, SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END) AS plays, SUM(wagered) AS wagered,
                      big_sub(SUM(payout), SUM(wagered)) AS net
               FROM game_log WHERE guild_id=? AND user_id=? AND ts>=? GROUP BY game""", args)
        per_game = [dict(r) for r in await cur.fetchall()]
        cur = await self.stats_conn.execute(
            """SELECT game, wagered, payout, big_sub(payout, wagered) AS profit, ts FROM game_log
               WHERE guild_id=? AND user_id=? AND ts>=? AND big_cmp(payout, wagered) > 0
               ORDER BY big_key(big_sub(payout, wagered)) DESC LIMIT 1""", args)
        best = await cur.fetchone()
        cur = await self.stats_conn.execute(
            """SELECT game, wagered, payout, big_sub(wagered, payout) AS loss, ts FROM game_log
               WHERE guild_id=? AND user_id=? AND ts>=? AND big_cmp(wagered, payout) > 0
               ORDER BY big_key(big_sub(wagered, payout)) DESC LIMIT 1""", args)
        worst = await cur.fetchone()
        cur = await self.stats_conn.execute(
            """SELECT kind, COUNT(*) AS n,
                      COALESCE(SUM(CASE WHEN kind='pay' THEN big_neg(amount) ELSE amount END), 0) AS amount
               FROM money_log WHERE guild_id=? AND user_id=? AND ts>=? GROUP BY kind""", args)
        money = {r["kind"]: dict(r) for r in await cur.fetchall()}
        # Payments are logged under the sender; this player's incoming ones are found by recipient.
        cur = await self.stats_conn.execute(
            """SELECT COUNT(*) AS n, COALESCE(SUM(amount), 0) AS amount FROM money_log
               WHERE guild_id=? AND other_id=? AND kind='pay' AND ts>=?""", args)
        received = dict(await cur.fetchone())
        if received["n"]:
            money["received"] = received
        return {**totals, "per_game": per_game, "best": dict(best) if best else None,
                "worst": dict(worst) if worst else None, "money": money}

    async def server_stats(self, guild_id: int, since: float = 0, days: int = 14) -> dict:
        """Aggregates game_log / money_log for the server. `since` is a unix timestamp (0 = all time).
        `daily` always covers the last `days` days, whatever the period, for the per-day chart."""
        q = self.stats_conn.execute
        args = (guild_id, since)
        played = "guild_id=? AND ts>=? AND wagered>0"  # lottery jackpots are logged as 0-wager payouts

        async def one(sql, params=args):
            return await (await q(sql, params)).fetchone()

        async def many(sql, params=args):
            return await (await q(sql, params)).fetchall()

        totals = await one(f"""SELECT COUNT(*) AS games, COALESCE(SUM(wagered),0) AS wagered,
                                  COUNT(DISTINCT user_id) AS players,
                                  COALESCE(SUM(CASE WHEN big_cmp(payout, wagered) > 0 THEN 1 ELSE 0 END),0) AS wins
                               FROM counted_game_log WHERE {played}""")
        paid = await one("SELECT COALESCE(SUM(payout),0) AS paid FROM counted_game_log WHERE guild_id=? AND ts>=?")
        games = await many("""SELECT game, SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END) AS plays,
                                     SUM(wagered) AS wagered, SUM(payout) AS paid
                              FROM counted_game_log WHERE guild_id=? AND ts>=?
                              GROUP BY game ORDER BY big_key(SUM(wagered)) DESC""")
        biggest_win = await one("""SELECT user_id, game, wagered, payout, big_sub(payout, wagered) AS profit
                                   FROM counted_game_log WHERE guild_id=? AND ts>=? AND big_cmp(payout, wagered) > 0
                                   ORDER BY big_key(big_sub(payout, wagered)) DESC LIMIT 1""")
        biggest_loss = await one("""SELECT user_id, game, wagered, payout, big_sub(wagered, payout) AS loss
                                    FROM counted_game_log WHERE guild_id=? AND ts>=? AND big_cmp(wagered, payout) > 0
                                    ORDER BY big_key(big_sub(wagered, payout)) DESC LIMIT 1""")
        best_mult = await one(f"""SELECT user_id, game, wagered, payout, CAST(payout AS REAL) / wagered AS mult
                                  FROM counted_game_log WHERE {played} AND game != 'poker' AND big_cmp(wagered, ?) >= 0
                                  ORDER BY mult DESC, payout DESC LIMIT 1""", (guild_id, since, config.MIN_BET))
        per_user = await many("""SELECT user_id, SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END) AS plays,
                                        SUM(wagered) AS wagered, big_sub(SUM(payout), SUM(wagered)) AS net
                                 FROM counted_game_log WHERE guild_id=? AND ts>=? GROUP BY user_id""")
        hours = await many(f"""SELECT CAST(strftime('%H', ts, 'unixepoch', 'localtime') AS INTEGER) AS hour,
                                      COUNT(*) AS n FROM counted_game_log WHERE {played} GROUP BY hour""")
        start_day = time.time() - (days - 1) * 86400
        daily = await many(f"""SELECT date(ts, 'unixepoch', 'localtime') AS day, SUM(wagered) AS wagered,
                                      COUNT(*) AS games
                               FROM counted_game_log WHERE {played} GROUP BY day""",
                           (guild_id, start_day - 86400))
        money = await many("""SELECT kind, COUNT(*) AS n, SUM(amount) AS amount,
                                     COALESCE(SUM(CASE WHEN big_cmp(amount, 0) > 0 THEN amount END), 0) AS added,
                                     COALESCE(big_neg(SUM(CASE WHEN big_cmp(amount, 0) < 0 THEN amount END)), 0)
                                         AS removed
                              FROM counted_money_log WHERE guild_id=? AND ts>=? GROUP BY kind""")
        economy = await one("""SELECT COALESCE(SUM(balance),0) AS circulating, COUNT(*) AS accounts
                               FROM counted_users WHERE guild_id=?""", (guild_id,))
        richest = await one(f"SELECT user_id, balance FROM counted_users WHERE guild_id=? AND {NOT_HIDDEN} "
                            "ORDER BY big_key(balance) DESC LIMIT 1", (guild_id, guild_id))
        in_play = await one("SELECT COALESCE(SUM(amount),0) AS a FROM counted_escrow WHERE guild_id=?", (guild_id,))
        pot = await one("SELECT COALESCE(SUM(pot),0) AS p FROM lottery WHERE guild_id=?", (guild_id,))
        first = await one("SELECT MIN(ts) AS t FROM counted_game_log WHERE guild_id=?", (guild_id,))
        # Per game, for judging its odds: only plays since its odds last changed (/config odds-reset).
        resets = await self.get_setting(guild_id, "odds_reset", {})
        returns = []
        for g in games:
            start = max(since, resets.get(g["game"], 0))
            if start == since:
                returns.append(dict(g))
                continue
            r = await one("""SELECT COALESCE(SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END),0) AS plays,
                                    COALESCE(SUM(wagered),0) AS wagered, COALESCE(SUM(payout),0) AS paid
                             FROM counted_game_log WHERE guild_id=? AND game=? AND ts>=?""", (guild_id, g["game"], start))
            returns.append({"game": g["game"], **dict(r)})

        users = [dict(r) for r in per_user]
        by = lambda key, rev=True: max(users, key=key) if rev else min(users, key=key)  # noqa: E731
        return {
            "games": totals["games"], "wagered": totals["wagered"], "paid": paid["paid"],
            "players": totals["players"], "wins": totals["wins"],
            "per_game": [dict(r) for r in games],
            "returns": returns,
            "biggest_win": dict(biggest_win) if biggest_win else None,
            "biggest_loss": dict(biggest_loss) if biggest_loss else None,
            "best_mult": dict(best_mult) if best_mult else None,
            "high_roller": by(lambda u: u["wagered"]) if users else None,
            "most_active": by(lambda u: u["plays"]) if users else None,
            "luckiest": by(lambda u: u["net"]) if users else None,
            "unluckiest": by(lambda u: u["net"], rev=False) if users else None,
            "hours": {r["hour"]: r["n"] for r in hours},
            "daily": {r["day"]: (r["wagered"], r["games"]) for r in daily},
            "money": {r["kind"]: dict(r) for r in money},
            "circulating": economy["circulating"] + in_play["a"], "accounts": economy["accounts"],
            "richest": dict(richest) if richest else None,
            "lottery_pot": pot["p"],
            "tracking_since": first["t"],
        }
