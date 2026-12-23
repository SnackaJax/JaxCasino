"""The admin panel's copy, in memory, of the tables its statistics read.

The database file is slow to read in full (Docker on Windows reads it through a file share), and one Overview goes
through the whole history several times. So the panel keeps a copy in memory. Every request first brings it up to date,
which is quick: the history tables only ever grow, so only their new rows are read; the few small tables are read again.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import sqlite3
from typing import AsyncIterator

import aiosqlite

from database import STATS_VIEWS, Database
from utils import bignum

log = logging.getLogger("jaxcasino.adminpanel")

# A query on another table needs that table added to one of these.
GROWING = ("game_log", "money_log", "balance_log", "admin_log")          # rows are added, never changed or removed
SMALL = ("users", "escrow", "lottery", "settings", "stats_resets")       # copied whole
# Only in the copy: the overview reads every balance change of a period.
EXTRA = "CREATE INDEX balance_log_ts ON balance_log (guild_id, ts)"


class StatsCopy:
    def __init__(self, db: Database):
        self.db = db
        self.conn: aiosqlite.Connection | None = None
        self.lock = asyncio.Lock()
        self._version: int | None = None      # changes whenever another connection commits to the file
        self._closed = False

    @contextlib.asynccontextmanager
    async def open(self) -> AsyncIterator[Database]:
        """The database with its statistics read from the up-to-date copy: `async with panel.stats.open() as db`. One
        request at a time (they share one connection), so all its numbers are from the same moment. Everything but the
        statistics still goes to the real database. If the copy can't be made, the statistics come from the file."""
        async with self.lock:
            try:
                usable = await self._refresh()
            except (sqlite3.Error, ValueError):
                log.exception("Admin panel: couldn't update the statistics in memory, reading them from the file")
                await self._drop()
                usable = False
            if not usable:
                yield self.db
                return
            view = copy.copy(self.db)
            view.stats_conn = self.conn
            yield view

    async def warm_up(self) -> None:
        """Makes the copy ahead of the first page."""
        async with self.open():
            pass

    async def close(self) -> None:
        async with self.lock:
            self._closed = True
            await self._drop()

    async def _drop(self) -> None:
        conn, self.conn, self._version = self.conn, None, None
        if conn is not None:
            await conn.close()

    async def _refresh(self) -> bool:
        if self._closed or self.db.path == ":memory:":
            return False
        new = self.conn is None
        if new:
            self.conn = await aiosqlite.connect(":memory:", factory=bignum.Connection)
            self.conn.row_factory = bignum.money_row
            await self.conn.execute("ATTACH ? AS disk", (self.db.path,))
        conn = self.conn
        version = (await conn.execute_fetchall("PRAGMA disk.data_version"))[0][0]
        if version == self._version:
            return True
        await conn.execute("PRAGMA query_only=OFF")
        await conn.execute("BEGIN")            # everything below reads the file as it is at one moment
        try:
            if new:
                await self._create(conn)
            for t in GROWING:
                have, there = (await conn.execute_fetchall(
                    f"SELECT (SELECT COALESCE(MAX(id), 0) FROM main.{t}), (SELECT COALESCE(MAX(id), 0) FROM disk.{t})"))[0]
                if there < have:               # not a table that only grew: take it again
                    await conn.execute(f"DELETE FROM main.{t}")
                    have = 0
                if there > have:
                    await conn.execute(f"INSERT INTO main.{t} SELECT * FROM disk.{t} WHERE id > ?", (have,))
            for t in SMALL:
                await conn.execute(f"DELETE FROM main.{t}")
                await conn.execute(f"INSERT INTO main.{t} SELECT * FROM disk.{t}")
            if new:
                await conn.execute(EXTRA)
            await conn.commit()
        except BaseException:
            await conn.rollback()
            raise
        if new:
            await conn.executescript(STATS_VIEWS)
        await conn.execute("PRAGMA query_only=ON")
        self._version = version
        return True

    async def _create(self, conn: aiosqlite.Connection) -> None:
        """The same tables and indexes as the file has (not its triggers: they'd log the copied balances)."""
        names = GROWING + SMALL
        rows = await conn.execute_fetchall(
            f"""SELECT sql FROM disk.sqlite_master WHERE type IN ('table', 'index') AND sql IS NOT NULL
                AND tbl_name IN ({', '.join('?' * len(names))}) ORDER BY type DESC""", names)
        for r in rows:
            await conn.execute(r["sql"])
