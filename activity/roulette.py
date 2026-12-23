"""Live roulette inside the Discord Activity: one shared European wheel per server.

Everyone in a server who opens roulette (from any voice call or text channel) bets on the same table and sees
everyone's chips. The rules, spots and called bets are utils/roulette_engine.py.

A round: betting (the countdown of BET_TIME starts with the first chip, and stops again if every chip is taken back)
-> "no more bets" -> the spin (the number is drawn with the bot's secure RNG at that moment, never earlier) -> the
result -> payouts -> betting opens again. With nobody betting, the wheel waits.

Every player's chips of a round are one stake, held in escrow (game "roulette", the same name as /roulette in chat,
so /stats and /serverstats add them up) until the round is paid, so a bot restart mid-round refunds it. Taking
chips back (undo, clear) refunds that stake and takes the rest again.

Per-server switches (admin panel, settings table): roulette_la_partage (even-money bets get half back on zero) and
roulette_max_win (the most one spot can win; its stake limit is that divided by what it pays). Favourite layouts
are saved per player in the settings table too, under roulette_favs:<user id> (at most MAX_FAVS).

Websocket /ws/roulette. The page sends:
  {"type": "join", "session", "instance_id", "guild_id"}            first message
  {"type": "bet", "spot": key, "amount": int}                        one chip
  {"type": "call", "call": name, "unit": int, "width"?: int}         a called bet (snake, voisins, fin7, nb17, ...)
  {"type": "undo"} / {"type": "clear"} / {"type": "rebet"} / {"type": "double"}
  {"type": "fav_place", "i"} / {"type": "fav_save", "name"?} / {"type": "fav_replace", "i"}
  {"type": "fav_rename", "i", "name"} / {"type": "fav_delete", "i"} / {"type": "fav_restore", "i", "fav"}
  {"type": "chat", "id": int} or {"type": "chat", "text": str}      the same quick chats as blackjack
The server sends "welcome", "state" (the round, everyone's bets, the players), "bets" (one player's chips
changed), "me" (balance and favourites), "chat", "notice", "error" and "fatal".
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import aiohttp
from aiohttp import web

import config
from activity.blackjack import (CHAT_BURST, CHAT_GAP, CHAT_MAX, CHAT_WINDOW, EMOTES, PHRASES, QUICK_CHATS,
                                Rejected, clean_chat, now_ms)
from activity.fatal import parse_json, refuse
from utils import bignum
from utils import roulette_engine as E
from utils.economy import Wager
from utils.rng import rng

log = logging.getLogger("jaxcasino.activity.roulette")

GAME = "roulette"
BET_TIME = 20                 # seconds of betting after the first chip of a round
CLOSE_TIME = 1.5              # "no more bets" before the ball is spun
SPIN_TIME = 7.0               # the ball's run, start to pocket (the page animates it in this time)
RESULT_TIME = 2.5             # the number on the wheel's hub
PAYOUT_TIME = 4.5             # wins on the board before the chips are cleared
HISTORY = 40
MAX_FAVS = 5
FAV_NAME_MAX = 24
LA_PARTAGE_SETTING = "roulette_la_partage"
MAX_WIN_SETTING = "roulette_max_win"
DEFAULT_MAX_WIN = 35_000_000_000     # a straight up takes at most 1B, red or black 35B
FAV_KEY = "roulette_favs:{}"
COLOURS = 10                  # player colours on the page (an index each, kept for as long as the room is open)
EXACT_KEYS = frozenset({"balance"})
MAX_MESSAGES_PER_SECOND = 12
IDLE_STOP = 120               # a room with nobody looking and no chips stops its loop after this many seconds


def draw_result(room: "Room") -> int:
    """The winning number of a round (kept apart so a testing aid can replace it)."""
    return E.spin()


@dataclass
class Viewer:
    user_id: int
    name: str
    avatar: bool
    sockets: set = field(default_factory=set)


class Room:
    """The roulette wheel of one server and everyone who has it open. Lightning roulette
    (activity/lightning_roulette.py) is this with a storm before the spin: see before_spin and payout."""
    game = GAME                   # escrow, game log and /stats
    fav_key = FAV_KEY

    def __init__(self, hub: "RouletteHub", guild_id: int):
        self.hub = hub
        self.guild_id = guild_id
        self.viewers: dict[int, Viewer] = {}
        self.chats: dict[int, list[float]] = {}           # when each player last chatted (kept when they reopen the page)
        self.people: dict[int, tuple[str, bool]] = {}     # name and avatar of everyone who looked or bet this session
        self.colour: dict[int, int] = {}
        self.bets: dict[int, dict[str, int]] = {}          # this round: user -> spot -> stake
        self.wagers: dict[int, Wager] = {}
        self.undo: dict[int, list[list[tuple[str, int]]]] = {}
        self.last: dict[int, dict[str, int]] = {}          # last round's bets, for Rebet
        self.phase = "betting"
        self.deadline = 0                                  # ms; 0 while waiting for the first chip
        self.round = 1
        self.history: list[int] = []
        self.spin: dict | None = None
        self.wins: dict[int, int] = {}
        self.big: dict | None = None                       # the round's biggest single win, for the page's feed
        self.la_partage = False
        self.max_win = DEFAULT_MAX_WIN
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.task: asyncio.Task | None = None
        self.idle_since = time.monotonic()

    @property
    def settings(self):
        return self.hub.server.settings

    @property
    def db(self):
        return self.hub.server.db

    # ---------------------------------------------------------------- sending
    async def send(self, ws, data: dict) -> None:
        if ws.closed:
            return
        data["now"] = now_ms()
        try:
            await ws.send_str(bignum.compact_dumps(data, EXACT_KEYS))
        except (ConnectionResetError, RuntimeError, aiohttp.ClientError):
            pass

    async def to_user(self, user_id: int, data: dict) -> None:
        v = self.viewers.get(user_id)
        if v:
            await asyncio.gather(*(self.send(ws, dict(data)) for ws in list(v.sockets)))

    async def to_all(self, data: dict) -> None:
        await asyncio.gather(*(self.to_user(uid, data) for uid in list(self.viewers)))

    def colour_of(self, user_id: int) -> int:
        if user_id not in self.colour:
            used = {c for u, c in self.colour.items() if u in self.viewers or u in self.bets}
            self.colour[user_id] = next((c for c in range(COLOURS) if c not in used), len(self.colour) % COLOURS)
        return self.colour[user_id]

    def players(self) -> list[dict]:
        ids = list(self.viewers) + [u for u in self.bets if u not in self.viewers]
        out = []
        for uid in ids:
            name, avatar = self.people.get(uid, (str(uid), False))
            out.append({"id": str(uid), "name": name, "avatar": avatar, "colour": self.colour_of(uid),
                        "online": uid in self.viewers, "staked": sum(self.bets.get(uid, {}).values())})
        return out

    def state(self) -> dict:
        data = {"type": "state", "phase": self.phase, "deadline": self.deadline, "round": self.round,
                "history": self.history[:HISTORY], "players": self.players(),
                "bets": {str(u): b for u, b in self.bets.items() if b},
                "la_partage": self.la_partage, "max_win": self.max_win}
        if self.phase in ("spin", "result", "payout") and self.spin:
            data["spin"] = self.spin
        if self.phase == "payout":
            data["wins"] = {str(u): w for u, w in self.wins.items()}
            data["big"] = self.big
        return data

    async def push(self) -> None:
        await self.to_all(self.state())

    async def push_bets(self, user_id: int, call: str | None = None, chips: int = 0) -> None:
        data = {"type": "bets", "id": str(user_id), "bets": self.bets.get(user_id, {}),
                "colour": self.colour_of(user_id), "name": self.people.get(user_id, (str(user_id), False))[0]}
        if call:
            data["call"], data["chips"] = call, chips
        await self.to_all(data)

    async def push_me(self, user_id: int) -> None:
        if user_id in self.viewers:
            balance = await self.db.get_balance(self.guild_id, user_id)
            await self.to_user(user_id, {"type": "me", "balance": balance, "favs": await self.favs(user_id),
                                         "can_undo": bool(self.undo.get(user_id)),
                                         "last": self.last.get(user_id, {})})

    # ---------------------------------------------------------------- the round
    def ensure_running(self) -> None:
        if self.task is None or self.task.done():
            self.task = asyncio.create_task(self.run())

    async def run(self) -> None:
        try:
            while True:
                if not await self.betting():
                    return
                async with self.lock:
                    self.phase, self.deadline = "closed", 0
                    await self.push()
                await asyncio.sleep(CLOSE_TIME)
                await self.before_spin()
                async with self.lock:
                    result = draw_result(self)
                    self.spin = {"result": result, "start": now_ms(), "ms": int(SPIN_TIME * 1000),
                                 "seed": rng.randrange(1 << 30)}
                    self.phase = "spin"
                    await self.push()
                await asyncio.sleep(SPIN_TIME)
                async with self.lock:
                    await self.settle(result)
                    self.phase = "result"
                    self.history.insert(0, result)
                    del self.history[HISTORY:]
                    await self.push()
                await asyncio.sleep(RESULT_TIME)
                async with self.lock:
                    self.phase = "payout"
                    await self.push()
                    for uid in list(self.wins):
                        await self.push_me(uid)
                await asyncio.sleep(PAYOUT_TIME)
                async with self.lock:
                    self.bets.clear()
                    self.wagers.clear()
                    self.undo.clear()
                    self.wins, self.big, self.spin = {}, None, None
                    self.round += 1
                    self.phase = "betting"
                    await self.push()
                    for uid in list(self.viewers):
                        await self.push_me(uid)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Roulette: the wheel of guild %s stopped with an error", self.guild_id)

    async def betting(self) -> bool:
        """Waits through the betting phase. False when the room has been idle long enough to stop its loop."""
        while True:
            async with self.lock:
                has_bets = any(self.bets.values())
                if has_bets and not self.deadline:
                    self.deadline = now_ms() + BET_TIME * 1000
                    await self.push()
                elif not has_bets and self.deadline:
                    self.deadline = 0                 # every chip was taken back: the countdown stops
                    await self.push()
                if not has_bets and not self.viewers and time.monotonic() - self.idle_since > IDLE_STOP:
                    self.task = None
                    return False
                if has_bets and now_ms() >= self.deadline:
                    return True
                wait = (self.deadline - now_ms()) / 1000 if self.deadline else 30
                self.wake.clear()
            try:
                await asyncio.wait_for(self.wake.wait(), timeout=max(0.05, wait))
            except asyncio.TimeoutError:
                pass

    async def before_spin(self) -> None:
        """Between "no more bets" and the spin (nothing here; lightning roulette's storm)."""

    def payout(self, key: str, stake: int, result: int) -> int:
        """What one bet returns, stake included."""
        return E.payout(key, stake, result, self.la_partage)

    async def settle(self, result: int) -> None:
        self.wins, self.big = {}, None
        total_in = total_out = 0
        for uid, bets in self.bets.items():
            wager = self.wagers.get(uid)
            if not bets or wager is None:
                continue
            paid = 0
            for key, stake in bets.items():
                back = self.payout(key, stake, result)
                paid += back
                won = back - stake
                if won > 0 and (self.big is None or won > self.big["amount"]):
                    self.big = {"id": str(uid), "amount": won, "spot": key, "name": self.people.get(uid, ("", 0))[0]}
            try:
                await wager.settle(paid)
            except Exception:
                log.exception("Roulette: couldn't settle the bet of %s in %s (it stays in escrow)", uid, self.guild_id)
                continue
            self.wins[uid] = paid
            self.last[uid] = dict(bets)
            total_in += wager.stake
            total_out += paid
        log.info("Roulette round %s (guild %s): %s %s, staked %s by %s player(s), paid %s", self.round, self.guild_id,
                 result, E.colour(result), f"{total_in:,}", len(self.wins), f"{total_out:,}")

    # ---------------------------------------------------------------- chips
    def check_open(self) -> None:
        if self.phase != "betting":
            raise Rejected("Bets are closed. Wait for the next round.")

    def spot_limit(self, key: str) -> int:
        """The most one player can have on a spot (0: no limit)."""
        caps = [c for c in (E.max_stake(key, self.max_win), self.settings.max_bet) if c]
        return min(caps) if caps else 0

    async def add_chips(self, user_id: int, chips: list[tuple[str, int]], call: str | None = None) -> None:
        """Puts chips down all at once (one chip, a called bet, a rebet...). All or nothing."""
        self.check_open()
        if not chips:
            raise Rejected("There's nothing to put down.")
        adds: dict[str, int] = {}
        for key, amount in chips:
            if key not in E.SPOTS or not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
                raise Rejected("Invalid bet.")
            adds[key] = adds.get(key, 0) + amount
        mine = self.bets.get(user_id, {})
        for key, amount in adds.items():
            if amount < self.settings.min_bet:
                raise Rejected(f"The smallest chip is {self.settings.min_bet:,}.")
            cap = self.spot_limit(key)
            if cap and mine.get(key, 0) + amount > cap:
                left = cap - mine.get(key, 0)
                raise Rejected(f"The most on {E.SPOTS[key].name} is {bignum.short(cap)}"
                               + (f" ({bignum.short(left)} more)." if left > 0 else "."))
        total = sum(adds.values())
        wager = self.wagers.get(user_id)
        if wager is None:
            wager = await Wager.create(self.db, self.guild_id, user_id, total, self.game)
            if wager is None:
                raise Rejected("You don't have enough credits for that.")
            self.wagers[user_id] = wager
        elif not await wager.add_stake(total):
            raise Rejected("You don't have enough credits for that.")
        mine = self.bets.setdefault(user_id, {})
        for key, amount in adds.items():
            mine[key] = mine.get(key, 0) + amount
        self.undo.setdefault(user_id, []).append(list(adds.items()))
        self.wake.set()
        await self.push_bets(user_id, call, len(chips))
        await self.push_me(user_id)

    async def take_back(self, user_id: int, chips: list[tuple[str, int]] | None) -> None:
        """Takes chips back (None: all of them). The stake is refunded and what's left is taken again."""
        self.check_open()
        mine = self.bets.get(user_id, {})
        if not mine:
            raise Rejected("You have no chips down.")
        if chips is None:
            mine.clear()
        else:
            for key, amount in chips:
                left = mine.get(key, 0) - amount
                if left > 0:
                    mine[key] = left
                else:
                    mine.pop(key, None)
        wager = self.wagers.pop(user_id, None)
        if wager is not None:
            await wager.refund()
        rest = sum(mine.values())
        if rest:
            again = await Wager.create(self.db, self.guild_id, user_id, rest, self.game)
            if again is None:            # can't happen (the refund just paid it back), but never leave chips unpaid
                mine.clear()
                self.undo.pop(user_id, None)
            else:
                self.wagers[user_id] = again
        if not mine:
            self.bets.pop(user_id, None)
            self.undo.pop(user_id, None)
        self.wake.set()
        await self.push_bets(user_id)
        await self.push_me(user_id)

    # ---------------------------------------------------------------- favourites
    async def favs(self, user_id: int) -> list[dict]:
        raw = await self.db.get_setting(self.guild_id, self.fav_key.format(user_id), [])
        return [f for f in raw if isinstance(f, dict) and isinstance(f.get("bets"), dict)] if isinstance(raw, list) else []

    async def save_favs(self, user_id: int, favs: list[dict]) -> None:
        await self.db.set_setting(self.guild_id, self.fav_key.format(user_id), favs[:MAX_FAVS])

    @staticmethod
    def fav_name(raw, fallback: str) -> str:
        if not isinstance(raw, str):
            return fallback
        name = clean_chat(raw)[:FAV_NAME_MAX].strip()
        return name or fallback

    @staticmethod
    def clean_layout(bets) -> dict[str, int]:
        out = {}
        if isinstance(bets, dict):
            for k, v in list(bets.items())[:len(E.SPOTS)]:
                amount = bignum.json_int(v)
                if k in E.SPOTS and amount and amount > 0:
                    out[k] = amount
        return out

    def fav_index(self, favs: list, i) -> int:
        if not isinstance(i, int) or isinstance(i, bool) or not 0 <= i < len(favs):
            raise Rejected("That favourite is gone.")
        return i

    async def handle_fav(self, v: Viewer, kind: str, msg: dict) -> None:
        uid = v.user_id
        favs = await self.favs(uid)
        if kind == "fav_place":
            i = self.fav_index(favs, msg.get("i"))
            layout = self.clean_layout(favs[i]["bets"])
            if not layout:
                raise Rejected("That favourite is empty.")
            await self.add_chips(uid, list(layout.items()), favs[i].get("name") or "a favourite")
            return
        if kind in ("fav_save", "fav_replace"):
            mine = dict(self.bets.get(uid, {}))
            if not mine:
                raise Rejected("Put some chips down first, then save them.")
            if kind == "fav_save":
                if len(favs) >= MAX_FAVS:
                    await self.to_user(uid, {"type": "favs_full"})
                    return
                favs.append({"name": self.fav_name(msg.get("name"), f"Favourite {len(favs) + 1}"), "bets": mine})
                text = "Saved as a favourite."
            else:
                i = self.fav_index(favs, msg.get("i"))
                favs[i] = {"name": favs[i].get("name") or f"Favourite {i + 1}", "bets": mine}
                text = f"“{favs[i]['name']}” now holds your current bet."
        elif kind == "fav_rename":
            i = self.fav_index(favs, msg.get("i"))
            favs[i]["name"] = self.fav_name(msg.get("name"), favs[i].get("name") or f"Favourite {i + 1}")
            text = "Renamed."
        elif kind == "fav_delete":
            i = self.fav_index(favs, msg.get("i"))
            gone = favs.pop(i)
            await self.save_favs(uid, favs)
            await self.push_me(uid)
            # the page offers Undo, which sends the favourite back (fav_restore)
            await self.to_user(uid, {"type": "notice", "message": f"Deleted “{gone.get('name')}”.",
                                     "restore": {"i": i, "fav": gone}})
            return
        else:   # fav_restore: undo a delete
            fav = msg.get("fav")
            layout = self.clean_layout(fav.get("bets") if isinstance(fav, dict) else None)
            if not layout or len(favs) >= MAX_FAVS:
                raise Rejected("Couldn't bring that favourite back.")
            i = msg.get("i")
            i = i if isinstance(i, int) and not isinstance(i, bool) and 0 <= i <= len(favs) else len(favs)
            favs.insert(i, {"name": self.fav_name(fav.get("name"), "Favourite"), "bets": layout})
            text = "Favourite back."
        await self.save_favs(uid, favs)
        await self.push_me(uid)
        await self.to_user(uid, {"type": "notice", "message": text})

    # ---------------------------------------------------------------- messages
    async def handle(self, v: Viewer, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "chat":
            await self.chat(v, msg.get("id"), msg.get("text"))
            return
        async with self.lock:
            uid = v.user_id
            if kind == "bet":
                amount = bignum.json_int(msg.get("amount"))
                if amount is None or msg.get("spot") not in E.SPOTS:
                    raise Rejected("Invalid bet.")
                await self.add_chips(uid, [(msg["spot"], amount)])
            elif kind == "call":
                unit, width = bignum.json_int(msg.get("unit")), msg.get("width", 2)
                if not isinstance(width, int) or isinstance(width, bool):
                    raise Rejected("Invalid bet.")
                found = E.call(str(msg.get("call", "")), width)
                if unit is None or found is None:
                    raise Rejected("Invalid bet.")
                label, chips = found
                await self.add_chips(uid, [(k, unit * n) for k, n in chips], label)
            elif kind == "undo":
                steps = self.undo.get(uid)
                if not steps:
                    raise Rejected("Nothing to undo.")
                await self.take_back(uid, steps.pop())
            elif kind == "clear":
                await self.take_back(uid, None)
            elif kind == "rebet":
                last = self.last.get(uid)
                if not last:
                    raise Rejected("There's no bet to repeat yet.")
                await self.add_chips(uid, list(last.items()), "Rebet")
            elif kind == "double":
                mine = self.bets.get(uid)
                if not mine:
                    raise Rejected("Put some chips down first.")
                await self.add_chips(uid, list(mine.items()))
            elif kind in ("fav_place", "fav_save", "fav_replace", "fav_rename", "fav_delete", "fav_restore"):
                await self.handle_fav(v, kind, msg)

    async def chat(self, v: Viewer, chat_id, text=None) -> None:
        if text is not None:
            if not isinstance(text, str):
                raise Rejected("Invalid chat.")
            text = clean_chat(text)
            if not text:
                raise Rejected("Type something first.")
            if len(text) > CHAT_MAX:
                raise Rejected(f"That's too long (at most {CHAT_MAX} characters).")
        elif not isinstance(chat_id, int) or isinstance(chat_id, bool) or not 0 <= chat_id < len(QUICK_CHATS):
            raise Rejected("Invalid chat.")
        now = time.monotonic()
        chats = self.chats[v.user_id] = [x for x in self.chats.get(v.user_id, ()) if now - x < CHAT_WINDOW]
        if len(chats) >= CHAT_BURST or (chats and now - chats[-1] < CHAT_GAP):
            raise Rejected("Easy there! One at a time.")
        chats.append(now)
        data = {"type": "chat", "from": str(v.user_id), "name": v.name}
        if text is not None:
            data["text"] = text
        else:
            data["id"] = chat_id
        await self.to_all(data)


class RouletteHub:
    game = GAME                   # for ActivityServer.admit (the admin panel's messages to a game)

    def __init__(self, server):
        self.server = server          # activity.server.ActivityServer
        self.rooms: dict[int, Room] = {}

    async def stop(self) -> None:
        """Bot shutdown: stops the wheels. Chips that are down stay in escrow and are refunded when the bot starts
        again, like every other game."""
        for room in self.rooms.values():
            if room.task:
                room.task.cancel()

    async def set_setting(self, guild_id: int, key: str, value) -> None:
        """The admin panel changed La Partage or the payout limit (it's already saved). It counts from now: a round
        that's spinning is paid with it, and everyone looking sees it."""
        room = self.rooms.get(guild_id)
        if room is None:
            return
        async with room.lock:
            if key == LA_PARTAGE_SETTING:
                room.la_partage = bool(value)
            elif key == MAX_WIN_SETTING:
                room.max_win = max(0, int(value))
            else:
                return
            log.info("Roulette: %s set to %r in %s", key, value, guild_id)
            await room.push()

    async def room(self, guild_id: int) -> Room:
        room = self.rooms.get(guild_id)
        if room is None:
            room = self.rooms[guild_id] = Room(self, guild_id)
            room.la_partage = bool(await self.server.db.get_setting(guild_id, LA_PARTAGE_SETTING, False))
            mw = bignum.json_int(await self.server.db.get_setting(guild_id, MAX_WIN_SETTING, DEFAULT_MAX_WIN))
            room.max_win = DEFAULT_MAX_WIN if mw is None else max(0, mw)
        return room

    def welcome(self, user_id: int) -> dict:
        s = self.server.settings
        self.server.voice.wake()
        return {"type": "welcome", "you": str(user_id), "min_bet": s.min_bet, "max_bet": s.max_bet,
                "bet_time": BET_TIME, "close_time": CLOSE_TIME, "spin_time": SPIN_TIME, "result_time": RESULT_TIME,
                "payout_time": PAYOUT_TIME, "max_favs": MAX_FAVS, "fav_name_max": FAV_NAME_MAX,
                "pays": {k: s.pays for k, s in E.SPOTS.items()},
                "calls": {k: {"name": n, "chips": [list(c) for c in chips]} for k, (n, chips) in E.CALLS.items()},
                "neighbours_max": E.NEIGHBOURS_MAX, "order": list(E.ORDER),
                "server_voice": self.server.voice.available, "emotes": EMOTES, "phrases": PHRASES}

    async def websocket(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20, max_msg_size=4096)
        await ws.prepare(request)
        room: Room | None = None
        viewer: Viewer | None = None
        try:
            first = await ws.receive(timeout=20)
            if first.type != aiohttp.WSMsgType.TEXT:
                return ws
            hello = parse_json(first.data)
            session, guild_id, member, problem = await self.server.admit(hello, ws, self.game)
            if problem:
                await refuse(ws, problem)
                return ws
            room = await self.room(guild_id)
            uid = session.user_id
            viewer = room.viewers.get(uid)
            if viewer is None:
                viewer = room.viewers[uid] = Viewer(uid, member["name"], bool(member.get("avatar_url")))
            room.people[uid] = (member["name"], bool(member.get("avatar_url")))
            if member.get("avatar_url"):
                self.server.avatars[uid] = member["avatar_url"]
            viewer.sockets.add(ws)
            room.colour_of(uid)
            await room.send(ws, self.welcome(uid))
            async with room.lock:
                room.ensure_running()
                await room.push()
            await room.push_me(uid)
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
                        await room.send(ws, {"type": "pong"})
                        continue
                    await room.handle(viewer, data)
                except Rejected as e:
                    await room.send(ws, {"type": "error", "message": str(e)})
                except (ValueError, TypeError):
                    continue
                except Exception:
                    log.exception("Roulette: error handling %r from %s", msg.data[:200], viewer.user_id)
                    await room.send(ws, {"type": "error", "message": "Something went wrong with that."})
        except (asyncio.TimeoutError, ValueError, TypeError):
            pass
        finally:
            if viewer is not None and room is not None:
                viewer.sockets.discard(ws)
                if not viewer.sockets:
                    room.viewers.pop(viewer.user_id, None)   # their chips stay on the table and are paid as usual
                    if not room.viewers:
                        room.idle_since = time.monotonic()
                    room.wake.set()
                async with room.lock:
                    await room.push()
        return ws
