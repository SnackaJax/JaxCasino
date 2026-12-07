"""Lightning roulette inside the Discord Activity: live roulette (activity/roulette.py) with a storm before the spin.

Its own game: its own shared wheel per server, escrow game name, stats line, favourites and La Partage switch. The
name players see is config.LIGHTNING_ROULETTE_NAME (LIGHTNING_ROULETTE_NAME in .env).

A round: betting (20 s from the first chip) -> "no more bets" -> the storm: 1-5 numbers are struck, each with a
multiplier of 50x-500x (drawn with the bot's secure RNG at that moment, after every chip is down) -> the spin (the
number is drawn at that moment, apart from the strike) -> the result -> payouts. A straight up on a struck number
pays its multiplier (stake included); every other straight up pays 29:1; every other bet pays as in roulette. The
rules and odds are utils/lightning_engine.py. There's no limit on what a spot can win: a 500x is always paid in full.

Websocket /ws/lightning, with the same messages as /ws/roulette. "state" also carries "strikes" ({number: multiplier},
from the storm until the payout), "history_x" (next to "history": the winning number's multiplier, 0 if it wasn't
struck) and "hits" (today's biggest struck wins on this server); "welcome" also carries "name", "storm_time" and
"mults".
"""
from __future__ import annotations

import asyncio
import datetime as dt
import logging

import config
from activity import roulette as R
from utils import lightning_engine as L
from utils import roulette_engine as E

log = logging.getLogger("jaxcasino.activity.lightning")

GAME = "lightning"
STORM_TIME = 3.5              # seconds from the storm's start to the spin (the page strikes the numbers in this time)
LA_PARTAGE_SETTING = "lightning_la_partage"
FAV_KEY = "lightning_favs:{}"
HITS = 5                      # today's biggest struck wins that the page shows


class LightningRoom(R.Room):
    game = GAME
    fav_key = FAV_KEY

    def __init__(self, hub, guild_id: int):
        super().__init__(hub, guild_id)
        self.max_win = 0                              # no limit on what a spot can win
        self.strikes: dict[int, int] = {}
        self.history_x: list[int] = []
        self.hits: list[dict] = []
        self.hits_day = dt.date.today()

    async def before_spin(self) -> None:
        async with self.lock:
            self.strikes = L.strike()
            self.phase = "storm"
            await self.push()
        await asyncio.sleep(STORM_TIME)

    def payout(self, key: str, stake: int, result: int) -> int:
        return L.payout(key, stake, result, self.strikes, self.la_partage)

    async def settle(self, result: int) -> None:
        await super().settle(result)
        self.history_x.insert(0, self.strikes.get(result, 0))
        del self.history_x[R.HISTORY:]
        mult = self.strikes.get(result)
        if not mult:
            return
        if self.hits_day != dt.date.today():
            self.hits, self.hits_day = [], dt.date.today()
        for uid, bets in self.bets.items():
            stake = bets.get(f"n{result}")
            if stake and uid in self.wins:
                self.hits.append({"id": str(uid), "name": self.people.get(uid, ("", 0))[0], "n": result, "x": mult,
                                  "amount": stake * mult - stake})
        self.hits = sorted(self.hits, key=lambda h: (h["amount"], h["x"]), reverse=True)[:HITS]
        log.info("Lightning round %s (guild %s): %s was struck at %sx", self.round, self.guild_id, result, mult)

    def state(self) -> dict:
        data = super().state()
        if self.phase in ("storm", "spin", "result", "payout"):
            data["strikes"] = {str(n): m for n, m in self.strikes.items()}
        data["history_x"] = self.history_x[:R.HISTORY]
        if self.hits_day != dt.date.today():
            self.hits, self.hits_day = [], dt.date.today()
        data["hits"] = self.hits
        return data


class LightningHub(R.RouletteHub):
    game = GAME

    async def set_setting(self, guild_id: int, key: str, value) -> None:
        """The admin panel changed La Partage (it's already saved). It counts from now."""
        room = self.rooms.get(guild_id)
        if room is None or key != LA_PARTAGE_SETTING:
            return
        async with room.lock:
            room.la_partage = bool(value)
            log.info("Lightning: %s set to %r in %s", key, value, guild_id)
            await room.push()

    async def room(self, guild_id: int) -> LightningRoom:
        room = self.rooms.get(guild_id)
        if room is None:
            room = self.rooms[guild_id] = LightningRoom(self, guild_id)
            room.la_partage = bool(await self.server.db.get_setting(guild_id, LA_PARTAGE_SETTING, False))
        return room

    def welcome(self, user_id: int) -> dict:
        data = super().welcome(user_id)
        data["pays"] = {k: L.pays(k) for k in E.SPOTS}
        data.update({"name": config.LIGHTNING_ROULETTE_NAME, "storm_time": STORM_TIME, "mults": list(L.MULT_WEIGHTS),
                     "max_strikes": max(L.COUNT_WEIGHTS)})
        return data
