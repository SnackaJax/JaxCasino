"""Web server for the bot's Discord Activity: a game menu with Spin Frenzy, Banger Bash, poker, blackjack and more.

Runs inside the bot process (see cogs/spinfrenzy.py) so it shares the bot's database and credits.

Routes
  GET  /                  the game menu (static/lobby.html)
  GET  /spinfrenzy        the Spin Frenzy page (static/index.html)
  GET  /bangerbash        the Banger Bash page (static/banger.html); its game server is activity/banger.py
  GET  /ws/banger         the Banger Bash connection (every player has their own slot)
  GET  /reefrush          the Reef Rush page (static/reef.html); its game server is activity/reef.py. Only
                          while REEF_RUSH_ENABLED=1 in .env (404 otherwise)
  GET  /ws/reef           the Reef Rush connection (every player has their own slot)
  GET  /raccoonheist      the Raccoon Heist page (static/heist.html); its game server is activity/heist.py. Only
                          while RACCOON_HEIST_ENABLED=1 in .env (404 otherwise)
  GET  /ws/heist          the Raccoon Heist connection (every player has their own vault)
  GET  /poker             the poker page (static/poker.html); its game server is activity/poker.py
  GET  /ws/poker          the poker connection (one poker room per server, with its tables)
  GET  /blackjack         the live blackjack page (static/blackjack.html); its game server is activity/blackjack.py
  GET  /ws/blackjack      the blackjack connection (one blackjack room per server, with its tables)
  GET  /holdem            the Easy Hold'em page (static/holdem.html); its game server is activity/holdem.py
  GET  /ws/holdem         the Easy Hold'em connection (one room per server, with its tables)
  GET  /roulette          the live roulette page (static/roulette.html); its game server is activity/roulette.py
  GET  /ws/roulette       the roulette connection (one shared wheel per server)
  GET  /lightning         lightning roulette (static/lightning-roulette.html, named config.LIGHTNING_ROULETTE_NAME);
                          its game server is activity/lightning_roulette.py
  GET  /ws/lightning      the lightning roulette connection (one shared wheel per server)
  GET  /static/...        scripts, styles and the vendored Discord Embedded App SDK
  GET  /api/config        public settings the page needs (the application's client id)
  POST /api/token         exchanges the OAuth2 code from the SDK for an access token and a game session
  POST /api/start-game    the game the player picked in /casino, for the menu to open straight away
  POST /api/voice         a line for the blackjack dealer to say, as a WAV made on this machine (activity/voice.py)
  GET  /avatar/{user_id}  avatar of a player who is in a game (Discord's CDN is blocked inside Activities)
  GET  /ws                the live game: one shared round loop per Activity instance
  /login, /auth/callback, /api/web/...   playing on a website with "Log in with Discord" (WEB_LOGIN_URL; see
                          activity/weblogin.py). Website players of one server share the table "web-<server id>".

Every Activity instance (everyone in the same voice call who opened the game) shares one wheel. A round is:
betting -> Boost Reel -> spin -> result -> bonus round (when a bonus segment wins) -> payouts.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import re
import secrets
import time
import weakref
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Awaitable, Callable

import aiohttp
from aiohttp import web

import config
from activity import engine
from activity.banger import BangerHub
from activity.blackjack import BlackjackHub
from activity.heist import HeistHub
from activity.holdem import HoldemHub
from activity.roulette import RouletteHub
from activity.lightning_roulette import LightningHub
from activity.pagemeta import PageCache
from activity.poker import PokerHub
from activity.reef import ReefHub
from activity.voice import DealerVoice
from activity.weblogin import WEB_INSTANCE, WEB_SETTING, ListGuilds, WebLogin
from utils.economy import Wager
from utils.rng import rng
from activity.fatal import crux_problem, fatal_text, parse_json, refuse
from utils import bignum

log = logging.getLogger("jaxcasino.activity")

STATIC = Path(__file__).parent / "static"
API = "https://discord.com/api/v10"
GAME = "spinfrenzy"   # name used in the game log, /stats and /serverstats

SESSION_TTL = 12 * 60 * 60
START_GAME_TTL = 120         # how long a "/casino game:..." launch waits for the menu to open that game
GAME_PAGES = {"spinfrenzy": "/spinfrenzy", "bangerbash": "/bangerbash", "poker": "/poker",
              "blackjack": "/blackjack", "holdem": "/holdem", "roulette": "/roulette", "lightning": "/lightning",
              **({"reefrush": "/reefrush"} if config.REEF_RUSH_ENABLED else {}),
              **({"raccoonheist": "/raccoonheist"} if config.RACCOON_HEIST_ENABLED else {})}
IDLE_SHUTDOWN = 120          # an instance with nobody connected stops after this many seconds
MAX_MESSAGES_PER_SECOND = 15
HISTORY = 24

# Checking an Activity instance with Discord (see verified_guild)
INSTANCE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")   # Discord's instance ids, e.g. i-123-gc-456-789
INSTANCE_LOOKUP_TRIES = 3    # a 404 is asked again after 1s and 2s: a brand-new instance can take a moment to show up
INSTANCE_CACHE_TTL = 10 * 60
UNKNOWN_INSTANCE_TTL = 30      # seconds an instance Discord doesn't know isn't asked about again
UNKNOWN_INSTANCE = "Discord doesn't know this game session. Close the Activity and open it again."
# Questions to Discord about instances, per minute. A page can name any instance it likes, and Discord blocks the whole bot
# when it asks too much.
INSTANCE_LIMIT_PER_PLAYER = 10
INSTANCE_LIMIT_TOTAL = 100
# Sign-ins (/api/token). Every one makes the bot call Discord, and Discord temporarily bans an IP address that sends
# it too many invalid requests, so made-up codes mustn't be passed on unlimited.
TOKEN_LIMIT_PER_ADDRESS = 10   # per minute, from one address
TOKEN_LIMIT_TOTAL = 60         # per minute, from everyone together
MAX_SOCKETS_PER_USER = 8       # open game connections per player, over every game and device

# Phase lengths in seconds
T_BOOST = 3.6
T_SPIN = 7.5
T_RESULT = 3.0
T_PAYOUT = 5.0
T_COIN = {"reveal": 3.5, "flip": 5.0, "done": 3.5}
T_GRID = {"show": 3.5, "shuffle": 3.0, "pick": 10.0, "reveal": 6.0}
T_DROP_BOARD, T_DROP_EACH, T_DROP_DOUBLE, T_DROP_DONE = 3.5, 5.0, 2.0, 3.5
T_FRENZY = {"intro": 3.0, "pick": 9.0, "spin": 7.5, "done": 5.0}

ResolveMember = Callable[[int, int], Awaitable["dict | None"]]

ANNOUNCE_STYLES = ("info", "warning", "celebrate")   # how a message from the admin panel looks on the pages
ANNOUNCE_MAX = 300                                   # characters


def now_ms() -> int:
    return int(time.time() * 1000)


@dataclass
class Settings:
    rtp: float = 0.97
    bonus_weight: float = 1.5
    bonus_rtp: float = 1.0
    bet_seconds: int = 15
    max_win_mult: int = 10_000
    min_bet: int = 10
    max_bet: int = 0


@dataclass
class Session:
    user_id: int
    username: str
    expires: float
    web: bool = False   # signed in on the website (activity/weblogin.py), not inside Discord


@dataclass
class Player:
    user_id: int
    name: str
    avatar_url: str | None
    sockets: set = field(default_factory=set)
    bets: dict[str, int] = field(default_factory=dict)
    last_bets: dict[str, int] = field(default_factory=dict)
    wager: Wager | None = None
    grid_pick: int | None = None
    pointer: int | None = None
    payout: int = 0
    restart_presses: int = 0
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    @property
    def total(self) -> int:
        return sum(self.bets.values())

    def public(self) -> dict:
        return {"id": str(self.user_id), "name": self.name, "avatar": bool(self.avatar_url),
                "bets": self.bets, "total": self.total, "payout": self.payout,
                "online": bool(self.sockets)}


class BetRejected(Exception):
    pass


class Instance:
    """One Activity instance: a shared wheel, its players and its round loop."""

    def __init__(self, server: "ActivityServer", instance_id: str, guild_id: int):
        self.server = server
        self.id = instance_id
        self.guild_id = guild_id
        self.players: dict[int, Player] = {}
        self.round = 0
        self.phase = "waiting"
        self.starts_at = 0
        self.ends_at = 0
        self.betting_open = False
        self.boost: engine.Boost | None = None
        self.stop: int | None = None
        self.result: str | None = None
        self.bonus: dict | None = None        # public view of the running bonus round
        self.history: list[dict] = []
        self.winners: list[dict] = []
        self.task: asyncio.Task | None = None
        self.empty_since: float | None = None

    # ------------------------------------------------------------------ connections
    @property
    def online(self) -> list[Player]:
        return [p for p in self.players.values() if p.sockets]

    def ensure_running(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run(), name=f"spinfrenzy-{self.id}")

    async def send(self, ws: web.WebSocketResponse, data: dict) -> None:
        if ws.closed:
            return
        data["now"] = now_ms()
        try:
            await ws.send_str(bignum.compact_dumps(data))   # big credits as strings
        except (ConnectionResetError, RuntimeError, aiohttp.ClientError):
            pass

    async def broadcast(self, data: dict) -> None:
        sockets = [ws for p in self.players.values() for ws in p.sockets]
        await asyncio.gather(*(self.send(ws, dict(data)) for ws in sockets))

    def state(self) -> dict:
        return {
            "type": "state", "round": self.round, "phase": self.phase, "starts_at": self.starts_at,
            "ends_at": self.ends_at,
            "boost": self.boost.to_dict() if self.boost else None, "stop": self.stop, "result": self.result,
            "bonus": self.bonus, "history": self.history, "winners": self.winners,
            "players": [p.public() for p in self.players.values() if p.sockets or p.total or p.payout],
        }

    async def push_state(self) -> None:
        await self.broadcast(self.state())

    async def push_me(self, player: Player, balance: int | None = None) -> None:
        if balance is None:
            balance = await self.server.db.get_balance(self.guild_id, player.user_id)
        data = {"type": "me", "balance": balance, "bets": player.bets, "last_bets": player.last_bets,
                "payout": player.payout, "grid_pick": player.grid_pick, "pointer": player.pointer}
        await asyncio.gather(*(self.send(ws, dict(data)) for ws in player.sockets))

    async def set_phase(self, phase: str, seconds: float) -> None:
        self.phase = phase
        self.starts_at = now_ms()
        self.ends_at = self.starts_at + int(seconds * 1000)
        await self.push_state()

    async def wait(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))

    # ------------------------------------------------------------------ bets
    async def add_bets(self, player: Player, additions: dict[str, int]) -> None:
        s = self.server.settings
        additions = {k: v for k, v in additions.items() if v > 0}
        if not additions:
            return
        for spot, amount in additions.items():
            if spot not in engine.SPOTS:
                raise BetRejected("That isn't a spot on the board.")
            if amount < s.min_bet:
                raise BetRejected(f"The minimum bet is {s.min_bet:,}.")
        extra = sum(additions.values())
        async with player.lock:
            if not self.betting_open:
                raise BetRejected("Betting is closed for this round.")
            if s.max_bet and player.total + extra > s.max_bet:
                raise BetRejected(f"The most you can bet in one round is {s.max_bet:,}.")
            if player.wager is None:
                wager = await Wager.create(self.server.db, self.guild_id, player.user_id, extra, GAME)
                if wager is None:
                    raise BetRejected("You don't have enough credits for that.")
                player.wager = wager
            elif not await player.wager.add_stake(extra):
                raise BetRejected("You don't have enough credits for that.")
            for spot, amount in additions.items():
                player.bets[spot] = player.bets.get(spot, 0) + amount
        await self.push_me(player)
        await self.push_state()

    async def clear_bets(self, player: Player) -> None:
        async with player.lock:
            if not self.betting_open:
                raise BetRejected("Betting is closed for this round.")
            if player.wager is None:
                return
            await player.wager.refund()
            player.wager = None
            player.bets = {}
        await self.push_me(player)
        await self.push_state()

    async def restart(self, player: Player) -> None:
        """The bot's /restart, from inside the Activity: same amount, presses and rules (database.restart)."""
        db = self.server.db
        needed = max(1, config.RESTART_PRESSES)
        async with player.lock:
            if player.wager is not None:
                raise BetRejected("You still have bets in this round. Wait for it to finish.")
            status, balance, until = await db.restart(self.guild_id, player.user_id, grant=False)
            if status == "ok":
                player.restart_presses += 1
                if player.restart_presses < needed:
                    status = "press"
                else:
                    player.restart_presses = 0
                    status, balance, until = await db.restart(self.guild_id, player.user_id, grant=True)
                    if status == "ok":
                        log.info("Spin Frenzy: user %s restarted with %s credits (balance %s)", player.user_id,
                                 f"{config.RESTART_AMOUNT:,}", f"{balance:,}")
            else:
                player.restart_presses = 0
        reply = {"type": "restart", "status": status, "done": player.restart_presses, "needed": needed,
                 "amount": config.RESTART_AMOUNT, "until": int(until * 1000) if until else 0}
        await asyncio.gather(*(self.send(ws, dict(reply)) for ws in player.sockets))
        await self.push_me(player, balance)

    async def handle(self, player: Player, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "bet":
            amount = msg.get("amount")
            if not isinstance(amount, int) or isinstance(amount, bool):
                raise BetRejected("Invalid amount.")
            await self.add_bets(player, {str(msg.get("spot")): amount})
        elif kind == "clear":
            await self.clear_bets(player)
        elif kind == "double":
            await self.add_bets(player, dict(player.bets))
        elif kind == "repeat":
            if player.bets:
                raise BetRejected("Clear your bets first, or use Double.")
            await self.add_bets(player, dict(player.last_bets))
        elif kind == "restart":
            await self.restart(player)
        elif kind == "pick_cell":
            cell = msg.get("cell")
            if (self.bonus and self.bonus.get("kind") == "grid" and self.bonus.get("stage") == "pick"
                    and player.bets.get("grid") and isinstance(cell, int) and 0 <= cell < engine.GRID_CELLS):
                player.grid_pick = cell
                self.bonus["picks"][str(player.user_id)] = cell
                await self.push_me(player)
                await self.push_state()
        elif kind == "pick_pointer":
            ptr = msg.get("pointer")
            if (self.bonus and self.bonus.get("kind") == "frenzy" and self.bonus.get("stage") == "pick"
                    and player.bets.get("frenzy") and isinstance(ptr, int) and 0 <= ptr < engine.FRENZY_POINTERS):
                player.pointer = ptr
                self.bonus["picks"][str(player.user_id)] = ptr
                await self.push_me(player)
                await self.push_state()

    # ------------------------------------------------------------------ the round loop
    async def run(self) -> None:
        log.info("Spin Frenzy instance %s started (guild %s)", self.id, self.guild_id)
        try:
            while True:
                if not self.online:
                    self.phase = "waiting"
                    self.empty_since = self.empty_since or time.time()
                    if time.time() - self.empty_since > IDLE_SHUTDOWN:
                        break
                    await asyncio.sleep(1)
                    continue
                self.empty_since = None
                try:
                    await self.play_round()
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("Spin Frenzy round %s in instance %s failed; refunding its bets", self.round, self.id)
                    await self.refund_all()
                    await self.broadcast({"type": "error", "message": "Something went wrong, so this round's "
                                                                       "bets were refunded."})
                    await asyncio.sleep(3)
        finally:
            await self.refund_all()
            self.server.instances.pop(self.id, None)
            log.info("Spin Frenzy instance %s stopped", self.id)

    async def refund_all(self) -> None:
        for p in self.players.values():
            async with p.lock:
                if p.wager and not p.wager.settled:
                    await p.wager.refund()
                p.wager = None
                p.bets = {}

    def bettors(self, spot: str) -> list[Player]:
        return [p for p in self.players.values() if p.bets.get(spot)]

    async def play_round(self) -> None:
        s = self.server.settings
        self.round += 1
        self.boost = self.stop = self.result = self.bonus = None
        self.winners = []
        for p in list(self.players.values()):
            p.payout = 0
            p.grid_pick = p.pointer = None
            if not p.sockets and not p.wager:
                del self.players[p.user_id]
        self.betting_open = True
        await self.set_phase("betting", s.bet_seconds)
        for p in self.online:
            await self.push_me(p)
        await self.wait(s.bet_seconds)

        # close betting, and let any bet that is being processed right now finish first
        self.betting_open = False
        for p in list(self.players.values()):
            async with p.lock:
                pass

        self.boost = engine.roll_boost(self.server.chances)
        await self.set_phase("boost", T_BOOST)
        await self.wait(T_BOOST)

        self.stop = engine.spin_wheel()
        self.result = engine.WHEEL[self.stop]
        await self.set_phase("spin", T_SPIN)
        await self.wait(T_SPIN)

        await self.set_phase("result", T_RESULT)
        await self.wait(T_RESULT)

        values: dict[int, float] = {}   # per player: winnings multiple of the winning spot (before boost)
        spot = self.result
        if spot in engine.NUMBERS:
            for p in self.bettors(spot):
                values[p.user_id] = engine.NUMBERS[spot]
        elif spot == "coin":
            v = await self.coin_toss()
            for p in self.bettors(spot):
                values[p.user_id] = v
        elif spot == "grid":
            values = await self.treasure_grid()
        elif spot == "drop":
            v = await self.peg_drop()
            for p in self.bettors(spot):
                values[p.user_id] = v
        else:
            values = await self.frenzy_wheel()

        staked: dict[str, int] = {}
        for p in self.players.values():
            if p.wager is not None:
                for k, amount in p.bets.items():
                    staked[k] = staked.get(k, 0) + amount
        await self.settle(values)
        boost_text = (f"{self.boost.spot} x{self.boost.mult}" + (" (hit)" if self.boost.spot == spot else "")
                      if self.boost.spot else "missed")
        bonus_text = ""
        if spot in engine.BONUSES and values:
            vals = sorted(set(values.values()))
            bonus_text = " value " + "/".join(f"{v:g}x" for v in vals)
        log.info("Spin Frenzy round %s (guild %s): landed %s%s, boost %s, staked %s, paid %s, bets %s",
                 self.round, self.guild_id, spot, bonus_text, boost_text, f"{sum(staked.values()):,}",
                 f"{sum(w['payout'] for w in self.winners):,}",
                 ", ".join(f"{k} {v:,}" for k, v in staked.items()) or "none")
        self.history.insert(0, {"spot": spot, "boost": self.boost.mult if self.boost.spot == spot else 1})
        del self.history[HISTORY:]
        await self.set_phase("payout", T_PAYOUT)
        await self.wait(T_PAYOUT)

    async def settle(self, values: dict[int, float]) -> None:
        s = self.server.settings
        boost = self.boost.mult if self.boost and self.boost.spot == self.result else 1
        self.winners = []
        for p in list(self.players.values()):
            async with p.lock:
                if p.wager is None:
                    continue
                stake = p.bets.get(self.result, 0)
                pay = engine.payout(stake, values[p.user_id], boost, s.max_win_mult) if stake else 0
                total = p.total
                balance = await p.wager.settle(pay)
                p.payout = pay
                p.last_bets = dict(p.bets)
                p.bets = {}
                p.wager = None
            if pay:
                self.winners.append({"id": str(p.user_id), "name": p.name, "payout": pay, "profit": pay - total})
            await self.push_me(p, balance)
        self.winners.sort(key=lambda w: -w["payout"])

    # ------------------------------------------------------------------ bonus rounds
    def _boost_for(self, spot: str) -> int:
        return self.boost.mult if self.boost and self.boost.spot == spot else 1

    def _participants(self, spot: str) -> list[str]:
        return [str(p.user_id) for p in self.bettors(spot)]

    async def bonus_stage(self, stage: str, seconds: float, **extra) -> None:
        self.bonus.update(stage=stage, **extra)
        await self.set_phase("bonus", seconds)
        await self.wait(seconds)

    async def coin_toss(self) -> int:
        game = engine.CoinToss.play()
        self.bonus = {"kind": "coin", "boost": self._boost_for("coin"), "players": self._participants("coin")}
        await self.bonus_stage("reveal", T_COIN["reveal"], sides=game.sides)
        await self.bonus_stage("flip", T_COIN["flip"], winner=game.winner)
        await self.bonus_stage("done", T_COIN["done"], value=game.value())
        return game.value()

    async def treasure_grid(self) -> dict[int, float]:
        game = engine.TreasureGrid.deal()
        self.bonus = {"kind": "grid", "boost": self._boost_for("grid"), "players": self._participants("grid"),
                      "cells": engine.GRID_CELLS, "picks": {}}
        await self.bonus_stage("show", T_GRID["show"], shown=game.shown_values())
        await self.bonus_stage("shuffle", T_GRID["shuffle"])
        await self.bonus_stage("pick", T_GRID["pick"])
        # anyone who didn't pick gets a random cell
        for p in self.bettors("grid"):
            if p.grid_pick is None:
                p.grid_pick = rng.randrange(engine.GRID_CELLS)
                self.bonus["picks"][str(p.user_id)] = p.grid_pick
        await self.bonus_stage("reveal", T_GRID["reveal"], values=game.cells)
        return {p.user_id: game.cells[p.grid_pick] for p in self.bettors("grid")}

    async def peg_drop(self) -> int:
        game = engine.PegDrop.play()
        self.bonus = {"kind": "drop", "boost": self._boost_for("drop"), "players": self._participants("drop"),
                      "slots": game.slots, "rows": engine.DROP_ROWS, "factor": 1, "drop": None, "drop_index": -1}
        await self.bonus_stage("board", T_DROP_BOARD)
        for i, d in enumerate(game.drops):
            self.bonus["factor"] = d["factor_before"]
            await self.bonus_stage("drop", T_DROP_EACH + (T_DROP_DOUBLE if d["double"] else 0),
                                   drop=d, drop_index=i)
        await self.bonus_stage("done", T_DROP_DONE, factor=game.factor, value=game.final,
                               final_slot=game.drops[-1]["slot"])
        return game.final

    async def frenzy_wheel(self) -> dict[int, float]:
        game = engine.FrenzyWheel.deal()
        self.bonus = {"kind": "frenzy", "boost": self._boost_for("frenzy"), "players": self._participants("frenzy"),
                      "segments": game.segments, "pointers": engine.POINTER_NAMES, "picks": {},
                      "spin": None, "spin_index": -1, "factors": [1] * engine.FRENZY_POINTERS,
                      "results": [None] * engine.FRENZY_POINTERS}
        await self.bonus_stage("intro", T_FRENZY["intro"])
        await self.bonus_stage("pick", T_FRENZY["pick"])
        for p in self.bettors("frenzy"):
            if p.pointer is None:
                p.pointer = rng.randrange(engine.FRENZY_POINTERS)
                self.bonus["picks"][str(p.user_id)] = p.pointer
        game.play()
        results: list = [None] * engine.FRENZY_POINTERS
        for i, spin in enumerate(game.spins):
            # results become known as each pointer settles on a value
            for ptr, seg in enumerate(spin["landed"]):
                if seg is not None and isinstance(game.segments[seg], int):
                    results[ptr] = game.results[ptr]
            self.bonus["spin"] = spin
            self.bonus["spin_index"] = i
            await self.bonus_stage("spin", T_FRENZY["spin"], factors_after=spin["factors"], results=list(results))
        await self.bonus_stage("done", T_FRENZY["done"], results=game.results, factors=game.factors)
        return {p.user_id: game.results[p.pointer] for p in self.bettors("frenzy")}


class ActivityServer:
    def __init__(self, db, settings: Settings, resolve_member: ResolveMember, client_secret: str,
                 bot_token: str, client_id: Callable[[], int | None], dev_guild_id: int | None = None,
                 web_url: str = "", list_guilds: ListGuilds | None = None):
        self.db = db
        self.settings = settings
        self.chances = engine.configure(settings.rtp, settings.bonus_weight, settings.bonus_rtp)
        log.info("Spin Frenzy payback per spot: %s", ", ".join(
            f"{s} {engine.spot_rtp(s, self.chances):.1%}" for s in engine.SPOTS))
        for s in engine.BONUSES:
            pays = engine.spot_rtp(s, self.chances)
            if pays > settings.bonus_rtp + 0.005:
                log.warning("Spin Frenzy: %s pays back %.1f%%, more than the %.1f%% that is set. Its prizes can't be made "
                            "smaller: lower SPIN_FRENZY_BONUS_WEIGHT or raise SPIN_FRENZY_BONUS_PAYBACK.", s, pays * 100,
                            settings.bonus_rtp * 100)
        self.resolve_member = resolve_member
        self.client_secret = client_secret
        self.bot_token = bot_token
        self.client_id = client_id
        self.dev_guild_id = dev_guild_id   # only set by activity/devserver.py: allows logins without Discord
        self.sessions: dict[str, Session] = {}
        self.instances: dict[str, Instance] = {}
        self.avatars: dict[int, str] = {}
        self.avatar_cache: dict[int, tuple[bytes, str]] = {}
        self.http: aiohttp.ClientSession | None = None
        self.runner: web.AppRunner | None = None
        self.banger = BangerHub(self)
        self.poker = PokerHub(self)
        self.blackjack = BlackjackHub(self)
        self.holdem = HoldemHub(self)
        self.voice = DealerVoice(config.DEALER_VOICE_MODEL, config.DEALER_VOICE_NAME)
        self.pages = PageCache(STATIC, config.WEB_LOGIN_URL)   # pages with their link-preview tags
        self.reef = ReefHub(self)
        self.heist = HeistHub(self)
        self.roulette = RouletteHub(self)
        self.lightning = LightningHub(self)
        self.start_with: dict[int, tuple[str, float]] = {}   # user id -> (game page, expiry): see want_game
        self.instance_guilds: dict[str, tuple[int | None, float]] = {}   # instance id -> (guild id, expiry)
        self.unknown_instances: dict[str, float] = {}   # instance ids Discord doesn't know -> until when not to ask again
        self.token_calls: dict[str, deque] = {}   # address ("" = everyone) -> times of recent sign-ins
        self.user_sockets: dict[int, weakref.WeakSet] = {}   # user id -> their open game connections
        # every open game connection -> (guild id, game, user id, name): who a message from the admin panel reaches
        self.connections: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
        self.signed_in_with: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()   # ... -> its Session
        # playing on a website too (WEB_LOGIN_URL): list_guilds(user id) gives the servers they can play in there
        self.web = WebLogin(self, web_url, list_guilds) if web_url and list_guilds else None

    # ------------------------------------------------------------------ lifecycle
    def app(self) -> web.Application:
        app = web.Application(client_max_size=64 * 1024, middlewares=[self.no_cache])
        app.add_routes([
            web.get("/", self.lobby),
            web.get("/favicon.ico", self.favicon),
            web.get("/spinfrenzy", self.index),
            web.get("/bangerbash", self.banger_page),
            web.get("/ws/banger", self.banger.websocket),
            web.get("/reefrush", self.reef_page),
            web.get("/ws/reef", self.reef.websocket),
            web.get("/raccoonheist", self.heist_page),
            web.get("/ws/heist", self.heist.websocket),
            web.get("/poker", self.poker_page),
            web.get("/ws/poker", self.poker.websocket),
            web.get("/blackjack", self.blackjack_page),
            web.get("/ws/blackjack", self.blackjack.websocket),
            web.get("/holdem", self.holdem_page),
            web.get("/ws/holdem", self.holdem.websocket),
            web.get("/roulette", self.roulette_page),
            web.get("/ws/roulette", self.roulette.websocket),
            web.get("/lightning", self.lightning_page),
            web.get("/ws/lightning", self.lightning.websocket),
            web.get("/api/config", self.api_config),
            web.post("/api/token", self.api_token),
            web.post("/api/start-game", self.api_start_game),
            web.post("/api/crux", self.api_crux),
            web.post("/api/voice", self.api_voice),
            web.get("/avatar/{user_id}", self.avatar),
            web.get("/ws", self.websocket),
            web.static("/static", STATIC),
        ])
        if self.dev_guild_id:
            app.add_routes([web.get("/api/dev-login", self.dev_login)])
        if self.web:
            app.add_routes(self.web.routes())
        return app

    async def start(self, host: str, port: int) -> None:
        self.http = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15))
        self.runner = web.AppRunner(self.app(), access_log=None)
        await self.runner.setup()
        await web.TCPSite(self.runner, host, port).start()
        await self.voice.start()
        log.info("Spin Frenzy Activity server listening on http://%s:%s", host, port)

    async def stop(self) -> None:
        await self.banger.stop()
        await self.poker.stop()
        await self.blackjack.stop()
        await self.holdem.stop()
        await self.reef.stop()
        await self.heist.stop()
        await self.roulette.stop()
        await self.lightning.stop()
        for inst in list(self.instances.values()):
            if inst.task:
                inst.task.cancel()
        for inst in list(self.instances.values()):
            if inst.task:
                try:
                    await inst.task
                except (asyncio.CancelledError, Exception):
                    pass
            await inst.refund_all()
        if self.runner:
            await self.runner.cleanup()
        if self.http:
            await self.http.close()

    @web.middleware
    async def no_cache(self, request: web.Request, handler):
        if "\0" in request.path:      # no file has a zero byte in its name, and the file system refuses to look
            raise web.HTTPNotFound()
        try:
            resp = await handler(request)
        except RecursionError:        # JSON nested thousands deep
            return web.json_response({"error": "bad request"}, status=400)
        if not request.path.startswith("/avatar/") and not request.path.startswith("/static/vendor/"):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    # ------------------------------------------------------------------ http
    def html_page(self, name: str, path: str) -> web.Response:
        """A page of the casino, with the tags for link previews (activity/pagemeta.py)."""
        text = self.pages.get(name, path)
        return web.Response(text=text, content_type="text/html")

    async def favicon(self, request: web.Request) -> web.StreamResponse:
        return web.FileResponse(STATIC / "favicon.ico", headers={"Cache-Control": "public, max-age=86400"})

    async def lobby(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("lobby.html", "/")

    async def index(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("index.html", "/spinfrenzy")

    async def banger_page(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("banger.html", "/bangerbash")

    async def reef_page(self, request: web.Request) -> web.StreamResponse:
        if not config.REEF_RUSH_ENABLED:
            raise web.HTTPNotFound()
        return self.html_page("reef.html", "/reefrush")

    async def heist_page(self, request: web.Request) -> web.StreamResponse:
        if not config.RACCOON_HEIST_ENABLED:
            raise web.HTTPNotFound()
        return self.html_page("heist.html", "/raccoonheist")

    async def poker_page(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("poker.html", "/poker")

    async def blackjack_page(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("blackjack.html", "/blackjack")

    async def holdem_page(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("holdem.html", "/holdem")

    async def roulette_page(self, request: web.Request) -> web.StreamResponse:
        return self.html_page("roulette.html", "/roulette")

    async def lightning_page(self, request: web.Request) -> web.StreamResponse:
        page = self.pages.get("lightning-roulette.html", "/lightning")
        return web.Response(text=page.replace("{{name}}", html.escape(config.LIGHTNING_ROULETTE_NAME)),
                            content_type="text/html")

    async def api_config(self, request: web.Request) -> web.Response:
        s = self.settings
        games = list(GAME_PAGES)
        return web.json_response({"client_id": str(self.client_id() or ""), "dev": bool(self.dev_guild_id),
                                  "min_bet": s.min_bet, "max_bet": s.max_bet, "games": games,
                                  "names": {"lightning": config.LIGHTNING_ROULETTE_NAME},
                                  "web_login": self.web is not None})

    def sign_in_allowed(self, request: web.Request) -> bool:
        """Counts a sign-in against the per-address and overall limits (TOKEN_LIMIT_*)."""
        return self.rate_ok(request, "token", TOKEN_LIMIT_PER_ADDRESS, TOKEN_LIMIT_TOTAL)

    def rate_ok(self, request: web.Request, bucket: str, per_address: int, total: int) -> bool:
        """Counts a request against a per-address and an overall limit per minute, kept apart per `bucket`."""
        # Behind a Cloudflare tunnel or a proxy every request comes from the tunnel, so the visitor's address is in a
        # header. A header can be made up by a caller, which is why there's an overall limit as well.
        address = (request.headers.get("CF-Connecting-IP") or request.headers.get("X-Forwarded-For", "").split(",")[0]
                   or request.remote or "?").strip()[:64]
        return self.count_ok(bucket, address, per_address, total)

    def count_ok(self, bucket: str, who, limit_each: int, total: int) -> bool:
        """Counts one more thing against a limit per minute for `who` and one for everyone together. False: too many."""
        now = time.monotonic()
        windows = []
        for key, limit in ((f"{bucket}:{who}", limit_each), (f"{bucket}:", total)):
            calls = self.token_calls.setdefault(key, deque())
            while calls and now - calls[0] > 60:
                calls.popleft()
            if len(calls) >= limit:
                return False
            windows.append(calls)
        for calls in windows:
            calls.append(now)
        if len(self.token_calls) > 10_000:   # forget addresses that haven't signed in for a minute
            for key in [k for k, v in self.token_calls.items() if not v or now - v[-1] > 60]:
                del self.token_calls[key]
        return True

    async def api_token(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            code = str(body["code"])
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "missing code"}, status=400)
        if not self.sign_in_allowed(request):
            log.warning("Activity: too many sign-ins, refused one (from %s)", request.remote)
            return web.json_response({"error": "Too many sign-ins right now. Wait a minute and reopen the Activity."},
                                     status=429)
        client_id = self.client_id()
        if not client_id or not self.client_secret:
            log.error("Spin Frenzy: DISCORD_CLIENT_SECRET is not set, so nobody can sign in to the Activity")
            return web.json_response({"error": "The bot owner hasn't finished setting up the Activity "
                                               "(DISCORD_CLIENT_SECRET is missing)."}, status=500)
        form = {"client_id": str(client_id), "client_secret": self.client_secret,
                "grant_type": "authorization_code", "code": code}
        try:
            async with self.http.post(f"{API}/oauth2/token", data=form) as r:
                token = await r.json(content_type=None)
                if r.status != 200 or not isinstance(token, dict) or "access_token" not in token:
                    log.warning("Spin Frenzy: OAuth code exchange failed (%s): %s", r.status, token)
                    return web.json_response({"error": "Discord sign-in failed. Try reopening the Activity."},
                                             status=401)
            access = token["access_token"]
            async with self.http.get(f"{API}/users/@me", headers={"Authorization": f"Bearer {access}"}) as r:
                if r.status != 200:
                    return web.json_response({"error": "Couldn't read your Discord account."}, status=401)
                user = await r.json()
            session = self.new_session(int(user["id"]), user.get("global_name") or user["username"])
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError) as e:
            # Discord unreachable, or an answer that isn't the JSON it should be (an outage page, for example)
            log.warning("Spin Frenzy: sign-in failed, Discord gave no usable answer: %r", e)
            return web.json_response({"error": "Couldn't reach Discord to sign you in. Try again in a moment."},
                                     status=502)
        return web.json_response({"access_token": access, "session": session})

    async def api_voice(self, request: web.Request) -> web.Response:
        """The blackjack dealer says a line: {"session", "text"} -> audio/wav. Signed-in players only, short lines,
        and a limit per player, so this can't be used as a free speech service."""
        try:
            body = await request.json()
            session = self.sessions.get(str(body["session"]))
            text = str(body["text"]).strip()
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "bad request"}, status=400)
        if session is None or session.expires < time.time():
            return web.json_response({"error": "session expired"}, status=401)
        if not text or len(text) > 240:
            return web.json_response({"error": "bad text"}, status=400)
        if not self.voice.allowed(session.user_id, text):
            return web.json_response({"error": "slow down"}, status=429)
        wav = await self.voice.say(text, session.user_id)
        if wav is None:
            return web.json_response({"error": "no voice"}, status=503)
        return web.Response(body=wav, content_type="audio/wav", headers={"Cache-Control": "private, max-age=3600"})

    def want_game(self, user_id: int, game: str) -> None:
        """/casino launched the Activity for this player with a game picked: the menu opens that game straight
        away when it signs them in, if that happens within START_GAME_TTL seconds."""
        if game in GAME_PAGES:
            self.start_with[user_id] = (game, time.time() + START_GAME_TTL)

    async def api_start_game(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
            session = self.sessions.get(str(body["session"]))
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "missing session"}, status=400)
        if session is None:
            return web.json_response({"game": None})
        game, expires = self.start_with.pop(session.user_id, (None, 0))
        return web.json_response({"game": GAME_PAGES[game] if game and expires > time.time() else None})

    async def dev_login(self, request: web.Request) -> web.Response:
        """Local testing without Discord (devserver.py only): ?user=<any number>&name=<name>."""
        try:
            uid = int(request.query.get("user", "1"))
        except ValueError:
            return web.json_response({"error": "user must be a number"}, status=400)
        name = request.query.get("name") or f"Tester {uid}"
        return web.json_response({"session": self.new_session(uid, name[:32]), "guild_id": str(self.dev_guild_id),
                                  "instance_id": "dev"})

    def new_session(self, user_id: int, username: str, web: bool = False) -> str:
        t = time.time()
        for k in [k for k, s in self.sessions.items() if s.expires < t]:
            del self.sessions[k]
        token = secrets.token_urlsafe(32)
        self.sessions[token] = Session(user_id, username, t + SESSION_TTL, web)
        return token

    async def avatar(self, request: web.Request) -> web.StreamResponse:
        try:
            uid = int(request.match_info["user_id"])
        except ValueError:
            raise web.HTTPNotFound()
        if uid not in self.avatar_cache:
            url = self.avatars.get(uid)
            if not url:
                raise web.HTTPNotFound()
            async with self.http.get(url) as r:
                if r.status != 200:
                    raise web.HTTPNotFound()
                if len(self.avatar_cache) > 500:
                    self.avatar_cache.clear()
                self.avatar_cache[uid] = (await r.read(), r.headers.get("Content-Type", "image/png"))
        body, ctype = self.avatar_cache[uid]
        return web.Response(body=body, content_type=ctype.split(";")[0],
                            headers={"Cache-Control": "public, max-age=3600"})

    async def verified_guild(self, instance_id: str, claimed_guild: int | None,
                             user_id: int) -> tuple[int | None, str | None]:
        """The guild of an Activity instance, checked with Discord: (guild id, problem).

        If Discord says the instance doesn't exist (404, asked INSTANCE_LOOKUP_TRIES times because a brand-new
        instance can take a moment to show up), the player is refused: otherwise a page could make up an instance
        for any server it likes. If Discord can't be asked at all (network trouble, a Discord error), the page's
        guild id is used, so an outage doesn't lock everyone out. Answers are remembered for INSTANCE_CACHE_TTL."""
        now = time.time()
        cached = self.instance_guilds.get(instance_id)
        if cached and cached[1] > now:
            return cached[0], None
        app_id = self.client_id()
        if not (app_id and self.bot_token and self.http):
            return claimed_guild, None
        if self.unknown_instances.get(instance_id, 0) > now:
            return None, UNKNOWN_INSTANCE
        if not self.count_ok("instance", user_id, INSTANCE_LIMIT_PER_PLAYER, INSTANCE_LIMIT_TOTAL):
            log.warning("Activity: too many instance lookups, refused one (user %s)", user_id)
            return None, "Too many games are being opened right now. Wait a minute and try again."
        url = f"{API}/applications/{app_id}/activity-instances/{instance_id}"
        for attempt in range(INSTANCE_LOOKUP_TRIES):
            if attempt:
                await asyncio.sleep(attempt)
            try:
                async with self.http.get(url, headers={"Authorization": f"Bot {self.bot_token}"}) as r:
                    if r.status == 200:
                        data = await r.json()
                        gid = (data.get("location") or {}).get("guild_id")
                        gid = int(gid) if gid else None
                        if str(user_id) not in [str(u) for u in data.get("users", [])]:
                            log.debug("User %s not (yet) listed in instance %s", user_id, instance_id)
                        if len(self.instance_guilds) > 2000:
                            self.instance_guilds = {k: v for k, v in self.instance_guilds.items() if v[1] > now}
                        self.instance_guilds[instance_id] = (gid, now + INSTANCE_CACHE_TTL)
                        return gid, None
                    if r.status != 404:
                        log.warning("Instance lookup for %s returned %s; using the page's guild id", instance_id,
                                    r.status)
                        return claimed_guild, None
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError):
                log.warning("Instance lookup for %s failed; using the page's guild id", instance_id, exc_info=True)
                return claimed_guild, None
            log.debug("Instance lookup for %s returned 404 (try %s of %s)", instance_id, attempt + 1,
                      INSTANCE_LOOKUP_TRIES)
        log.warning("Activity instance %s (user %s) is unknown to Discord; refused", instance_id, user_id)
        if len(self.unknown_instances) > 1000:
            self.unknown_instances = {k: v for k, v in self.unknown_instances.items() if v > now}
        self.unknown_instances[instance_id] = time.time() + UNKNOWN_INSTANCE_TTL
        return None, UNKNOWN_INSTANCE

    async def session_guild(self, session: Session, instance_id: str,
                            claimed: int | None) -> tuple[int | None, str | None]:
        """The server a connection plays in: (guild id, problem). Membership is checked afterwards (admit).

        A website session may only use a website table ("web-<server id>") of a server that has website play
        switched on; an Activity session only a real Activity instance, checked with Discord (verified_guild)."""
        web_table = WEB_INSTANCE.fullmatch(instance_id)
        if session.web:
            if self.web is None or web_table is None:
                return None, "Your login has expired. Reload the page."
            guild_id = int(web_table.group(1))
            if not await self.db.get_setting(guild_id, WEB_SETTING, False):
                return None, "Website play is switched off in this server. Play inside Discord with /casino."
            return guild_id, None
        if web_table is not None:
            return None, "Open the games from Discord: use /casino in a server."
        if self.dev_guild_id:
            return self.dev_guild_id, None
        return await self.verified_guild(instance_id, claimed, session.user_id)

    # ------------------------------------------------------------------ websocket
    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
        await ws.prepare(request)
        inst: Instance | None = None
        player: Player | None = None
        try:
            first = await ws.receive(timeout=20)
            if first.type != aiohttp.WSMsgType.TEXT:
                return ws
            hello = parse_json(first.data)
            inst, player, problem = await self.join(hello, ws)
            if problem:
                await refuse(ws, problem)
                return ws
            window_start, count = time.monotonic(), 0
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                t = time.monotonic()
                if t - window_start > 1:
                    window_start, count = t, 0
                count += 1
                if count > MAX_MESSAGES_PER_SECOND:
                    continue
                try:
                    data = parse_json(msg.data)
                    if not isinstance(data, dict):
                        continue
                    if data.get("type") == "ping":
                        await inst.send(ws, {"type": "pong"})
                        continue
                    await inst.handle(player, data)
                except BetRejected as e:
                    await inst.send(ws, {"type": "error", "message": str(e)})
                except (ValueError, TypeError):
                    continue
                except Exception:
                    log.exception("Spin Frenzy: error handling %r from %s", msg.data[:200], player.user_id)
                    await inst.send(ws, {"type": "error", "message": "Something went wrong with that."})
        except (asyncio.TimeoutError, ValueError, TypeError):
            pass
        finally:
            if player is not None:
                player.sockets.discard(ws)
                if inst is not None:
                    await inst.push_state()
        return ws

    async def admit(self, hello: dict, ws: web.WebSocketResponse, game: str = "") -> tuple[Session | None, int | None,
                                                                                         dict | None, str | None]:
        """Checks a page's first websocket message: (session, guild id, member, problem). Every game's connection
        comes through here, so this is also where a player's open connections are counted, and remembered with their
        game (spinfrenzy, blackjack, holdem, roulette, poker, banger, reef or heist; the admin panel's MESSAGE_GAMES) for messages
        from the admin panel."""
        if not isinstance(hello, dict) or hello.get("type") != "join":
            return None, None, None, "Bad hello."
        session = self.sessions.get(str(hello.get("session", "")))
        if session is None or session.expires < time.time():
            return None, None, None, "Your session expired. Close and reopen the Activity."
        instance_id = str(hello.get("instance_id") or "")
        if not INSTANCE_ID.fullmatch(instance_id):
            return None, None, None, "Missing instance."
        open_now = self.user_sockets.setdefault(session.user_id, weakref.WeakSet())
        for old in [w for w in open_now if w.closed]:
            open_now.discard(old)
        if len(open_now) >= MAX_SOCKETS_PER_USER:
            return None, None, None, "You have the casino open in too many places. Close some of them and try again."
        open_now.add(ws)      # counted before the checks below: those take a moment, and others can arrive meanwhile
        admitted = False
        try:
            guild_id, member, problem = await self._may_play(session, instance_id, hello.get("guild_id"))
            if problem:
                return None, None, None, problem
            self.connections[ws] = (guild_id, game, session.user_id, str(member.get("name") or session.user_id))
            self.signed_in_with[ws] = session
            admitted = True
            return session, guild_id, member, None
        finally:
            if not admitted:
                open_now.discard(ws)

    async def _may_play(self, session: Session, instance_id: str,
                        claimed) -> tuple[int | None, dict | None, str | None]:
        """Where this connection plays and as whom: (guild id, member, problem)."""
        try:
            claimed = int(claimed or 0) or None
            if claimed and not 0 < claimed < 1 << 63:
                claimed = None
        except (TypeError, ValueError, OverflowError):
            claimed = None
        guild_id, problem = await self.session_guild(session, instance_id, claimed)
        if problem:
            return None, None, problem
        if not guild_id:
            return None, None, "The games only work in a server's voice channel, not in DMs."
        member = await self.resolve_member(guild_id, session.user_id)
        if member is None:
            return None, None, "You need to be a member of this server (and the bot must be in it) to play."
        until = await self.db.crux_until(guild_id, session.user_id)
        if until:   # on a /crux break
            return None, None, crux_problem(until)
        return guild_id, member, None

    def online(self, guild_id: int) -> list[dict]:
        """Who has a game open in this server now: {id, name, game} for every player and game."""
        seen: dict[tuple[int, str], dict] = {}
        for ws, (gid, game, uid, name) in list(self.connections.items()):
            if gid == guild_id and not ws.closed:
                seen[(uid, game)] = {"id": str(uid), "name": name, "game": game}
        return sorted(seen.values(), key=lambda p: (p["game"], p["name"].lower()))

    async def announce(self, guild_id: int, text: str, game: str | None = None, user_id: int | None = None,
                       style: str = "info", seconds: int = 8, table: int | None = None,
                       instance: str | None = None) -> int:
        """A message from the admin panel, shown on top of the game (static/crux.js) to everyone with a game open in
        this server, or only those in one game, or one player. With `table` (poker or blackjack): only those looking
        at that table; with `instance` (Spin Frenzy): only those at that wheel. Returns how many players it reached."""
        text = str(text).strip()[:ANNOUNCE_MAX]
        data = json.dumps({"type": "announce", "text": text, "style": style if style in ANNOUNCE_STYLES else "info",
                           "seconds": max(3, min(int(seconds), 60)), "now": now_ms()})
        within: set | None = None      # the connections a table or wheel has open (None: no such limit)
        if table is not None and game in ("poker", "blackjack"):
            room = (self.poker if game == "poker" else self.blackjack).rooms.get(guild_id)
            within = {ws for v in (room.viewers.values() if room else ()) if v.watching == table for ws in v.sockets}
        elif instance is not None and game == "spinfrenzy":
            inst = self.instances.get(instance)
            players = inst.players.values() if inst is not None and inst.guild_id == guild_id else ()
            within = {ws for p in players for ws in p.sockets}
        targets = [(ws, uid) for ws, (gid, g, uid, _) in list(self.connections.items())
                   if gid == guild_id and not ws.closed and (game is None or g == game)
                   and (user_id is None or uid == user_id) and (within is None or ws in within)]

        async def send(ws) -> None:
            try:
                await ws.send_str(data)
            except (ConnectionResetError, RuntimeError, aiohttp.ClientError):
                pass
        await asyncio.gather(*(send(ws) for ws, _ in targets))
        reached = {uid for _, uid in targets}
        log.info("Activity: message from the admin panel to %s player(s) in guild %s (game %s%s): %r", len(reached),
                 guild_id, game or "all", f", table {table}" if table is not None else
                 f", wheel {instance}" if instance is not None else "", text[:80])
        return len(reached)

    async def kick_crux(self, guild_id: int, user_id: int, until: float) -> None:
        """A player just started a /crux: their open games in this server close and show the crux screen."""
        await self.close_games(crux_problem(until), guild_id, user_id)

    async def player_left(self, guild_id: int, user_id: int) -> None:
        """Someone left the server, or was kicked or banned: the games they still have open there stop."""
        await self.close_games("You're not a member of this server any more.", guild_id, user_id)

    async def close_games(self, problem: str, guild_id: int | None = None, user_id: int | None = None,
                          session: Session | None = None, web_only: bool = False) -> None:
        """Closes open games, with the reason on the screen: of one server, one player and/or one session. A player who
        is named also gets their chips from the poker table back (after the hand they're in)."""
        text = fatal_text(problem)

        async def close(ws) -> None:
            try:
                await ws.send_str(text)
                await asyncio.wait_for(ws.close(), 5)
            except Exception:
                pass         # already gone
        await asyncio.gather(*(close(ws) for ws, (gid, _, uid, _) in list(self.connections.items())
                               if not ws.closed and guild_id in (None, gid) and user_id in (None, uid)
                               and (session is None or self.signed_in_with.get(ws) is session)
                               and (not web_only or getattr(self.signed_in_with.get(ws), "web", False))))
        room = self.poker.rooms.get(guild_id)
        if room is not None and user_id is not None:
            await room.unseat(user_id)

    async def api_crux(self, request: web.Request) -> web.Response:
        """The menu asks right after signing in, so a player on a /crux break sees the crux screen straight away
        instead of picking a game first. {session, instance_id, guild_id} -> {until} (null: no crux)."""
        try:
            body = await request.json()
            session = self.sessions.get(str(body["session"]))
        except (ValueError, KeyError, TypeError):
            return web.json_response({"error": "missing session"}, status=400)
        if session is None or session.expires < time.time():
            return web.json_response({"until": None})
        instance_id = str(body.get("instance_id") or "")
        if not INSTANCE_ID.fullmatch(instance_id):
            return web.json_response({"until": None})
        try:
            claimed = int(body.get("guild_id") or 0) or None
            if claimed and not 0 < claimed < 1 << 63:
                claimed = None
        except (TypeError, ValueError, OverflowError):
            claimed = None
        guild_id, problem = await self.session_guild(session, instance_id, claimed)
        if problem or not guild_id:
            return web.json_response({"until": None})
        return web.json_response({"until": await self.db.crux_until(guild_id, session.user_id)})

    async def join(self, hello: dict, ws) -> tuple[Instance | None, Player | None, str | None]:
        session, guild_id, member, problem = await self.admit(hello, ws, "spinfrenzy")
        if problem:
            return None, None, problem
        instance_id = str(hello.get("instance_id"))[:100]

        inst = self.instances.get(instance_id)
        if inst is not None and inst.guild_id != guild_id:
            return None, None, "This game belongs to a different server."
        if inst is None:
            inst = self.instances[instance_id] = Instance(self, instance_id, guild_id)
        player = inst.players.get(session.user_id)
        if player is None:
            player = inst.players[session.user_id] = Player(session.user_id, member["name"], member.get("avatar_url"))
        else:
            player.name = member["name"]
        if member.get("avatar_url"):
            self.avatars[session.user_id] = member["avatar_url"]
        player.sockets.add(ws)
        inst.ensure_running()
        s = self.settings
        await inst.send(ws, {
            "type": "welcome", "you": str(session.user_id), "wheel": engine.WHEEL, "spots": engine.SPOTS,
            "names": engine.SPOT_NAMES, "numbers": engine.NUMBERS, "min_bet": s.min_bet, "max_bet": s.max_bet,
            "bet_seconds": s.bet_seconds, "max_win_mult": s.max_win_mult, "rtp": s.rtp,
            "restart_amount": config.RESTART_AMOUNT, "restart_presses": max(1, config.RESTART_PRESSES),
            "grid_cells": engine.GRID_CELLS, "frenzy_pointers": engine.POINTER_NAMES,
            "info": {
                "segments": engine.SEGMENT_COUNTS,
                "chances": {s: round(engine.land_chance(s), 4) for s in engine.SPOTS},
                "returns": {s: round(engine.spot_rtp(s, self.chances), 4) for s in engine.SPOTS},
                "boost_mults": list(engine.BOOST_MULTS),
                "coin": [min(engine.COIN_LOW), max(engine.COIN_HIGH)],
                # [lowest, highest, smallest big prize, fewest big prizes per game, most big prizes per game]
                "grid": [min(engine.GRID_VALUES), max(engine.GRID_HIGH), min(engine.GRID_HIGH),
                         min(engine.GRID_HIGH_COUNT), max(engine.GRID_HIGH_COUNT)],
                # [lowest, highest, most doubles, smallest big prize, chance of each edge slot]
                "drop": [min(engine.DROP_VALUES), max(engine.DROP_HIGH), engine.DROP_MAX_DOUBLES,
                         min(engine.DROP_HIGH), engine.DROP_EDGE_CHANCE],
                "frenzy": [min(engine.FRENZY_VALUES), max(engine.FRENZY_VALUES), engine.FRENZY_MAX_BOOSTS],
            },
        })
        await inst.send(ws, inst.state())
        await inst.push_me(player)
        await inst.push_state()
        return inst, player, None
