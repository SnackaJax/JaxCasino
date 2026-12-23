"""Easy Hold'em in the Discord Activity: live tables where everyone plays the same board against the dealer.

The rules are /holdem's (utils/holdem_engine.py; the chat version is cogs/holdem.py): an ante and the optional AA Bonus
side bet, two cards each, the flop, then call (2x the ante) or fold; the dealer qualifies with a pair of 4s. Every seat
gets its own two cards; the board and the dealer's hand are the same for the whole table. Everything a player bets in a
round is one escrow (game "holdem", the same name as the chat game so /stats adds them up), so a restart mid-round
refunds it.

Every server has one Easy Hold'em room: anyone in it sees its tables, can watch one, open a new one (minimum ante and
1-7 seats) or sit down. One seat per player.

A round: betting (the countdown starts with the first chip, and the cards come out early once everyone seated has
pressed Deal) -> "no more bets" -> two cards to every seat and the dealer, the flop -> the AA Bonus is paid -> everyone
decides at once, call or fold (DECIDE_TIME; whoever hasn't decided by then folds) -> the turn, the river, the dealer's
cards -> payouts -> the cards are cleared and betting opens again.

Per server (the admin panel's Game settings, read when the room opens and changed live through set_setting):
holdem_aa_bonus (the side bet can be played) and holdem_double_side (its wins are paid out, then doubled).

Websocket /ws/holdem. The page sends:
  {"type": "join", "session", "instance_id", "guild_id"}     first message
  {"type": "create", "min_bet": int, "max_players": int}    open a table and sit at it
  {"type": "watch", "table": id | null}                     look at a table (or back to the room list)
  {"type": "sit", "seat": int | null} / {"type": "leave"} / {"type": "stay"}   at the table you're watching
  {"type": "bet", "amount": int, "spot": "ante"|"aa"} / "clear" / "rebet" / "double_bet" / "ready"
  {"type": "act", "action": "call"|"fold"}                  while the table is deciding
  {"type": "chat", "id": int} / {"type": "chat", "text": str}   like blackjack's and poker's chat
The server sends "welcome", "room" (the list of tables), "table" (the table you're watching, with an "event"
describing what just happened, for the page's animations), "chat", "me" (balance), "settings" (the side bet switches
changed), "notice", "error" and "fatal".
"""
from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field

import aiohttp
from aiohttp import web

import config
from activity.blackjack import (CHAT_BURST, CHAT_GAP, CHAT_MAX, CHAT_WINDOW, MAX_BET_MULT, MIN_BETS, clean_chat,
                                min_bets, next_unlock)
from activity.fatal import parse_json, refuse
from activity.poker import EMOTES, PHRASES, QUICK_CHATS
from utils import bignum
from utils import holdem_engine as E
from utils.cards import Card, new_deck
from utils.economy import Wager

log = logging.getLogger("jaxcasino.activity.holdem")

GAME = "holdem"
AA_SETTING = "holdem_aa_bonus"          # the same switches as /holdem in chat (cogs/holdem.py)
DOUBLE_SETTING = "holdem_double_side"
LOG_KEEP = 100
LOG_SENT = 60
BET_TIME = 15                 # seconds of betting after the first chip of a round
DECIDE_TIME = 15              # seconds everyone has to call or fold
MAX_TIMEOUTS = 2              # decisions timed out in a row before a player is taken off the table
SIT_OUT_LIMIT = 5             # rounds in a row without a bet before a player is taken off the table
AWAY_RECHECK = 5              # seconds between looks at someone who is away but still has cards on the table
OFFLINE_GRACE = 60            # seconds a player who closed the Activity keeps an empty seat between rounds
MAX_TABLES = 8                # per server
MAX_SEATS = 7
EXACT_KEYS = frozenset({"balance"})
MAX_MESSAGES_PER_SECOND = 12
# pauses, so the page can animate each step
CLOSE_PAUSE = 1.2             # "no more bets" before the cards come out
DEAL_EACH = 0.22              # per card dealt to the seats and the dealer
FLOP_PAUSE = 1.8              # the flop slides out and turns over (and your own cards)
SIDE_PAUSE = 2.4              # the AA Bonus is paid before the decision
SIDE_DOUBLE_PAUSE = 1.2       # ...and this much longer when a win is paid double
STREET_PAUSE = 1.3            # the turn, then the river
REVEAL_PAUSE = 1.8            # the dealer's cards turn over, the hands are named
SETTLE_PAUSE = 4.5            # the payouts are shown before the cards are cleared
FOLDED_PAUSE = 0.7            # the streets go quicker when everybody folded


def now_ms() -> int:
    return int(time.time() * 1000)


def card(c: Card) -> dict:
    return {"r": c.rank_name, "s": c.suit}


def cards(cs: list[Card]) -> list[dict]:
    return [card(c) for c in cs]


class Rejected(Exception):
    pass


@dataclass(eq=False)
class Seat:
    user_id: int
    name: str
    avatar: bool
    ante: int = 0                    # this round's ante (while betting: what's on the spot)
    aa: int = 0                      # this round's AA Bonus
    call: int = 0                    # this round's call, once made
    wager: Wager | None = None
    ready: bool = False
    hole: list = field(default_factory=list)    # this round's two cards (empty when sitting the round out)
    decision: str = ""               # "" | "call" | "fold"
    aa_name: str = ""                # what the AA Bonus hit ("" none)
    aa_mult: int = 0
    aa_back: int = 0                 # what the AA Bonus pays back (stake included)
    result: E.Result | None = None
    won: int = 0                     # paid back last round, everything included
    last_ante: int = 0
    last_aa: int = 0
    leaving: bool = False
    timeouts: int = 0
    sat_out: int = 0
    streak: int = 0                  # rounds won in a row at this seat: a push leaves it, a loss ends it
    offline_since: float | None = None

    @property
    def staked(self) -> int:
        return self.ante + self.aa + self.call


class Table:
    def __init__(self, room: "Room", table_id: int, host_id: int, host_name: str, min_bet: int, max_players: int):
        self.room = room
        self.id = table_id
        self.host_id = host_id
        self.name = f"{host_name}'s table"
        self.min_bet = min_bet
        cap = room.hub.server.settings.max_bet
        self.max_bet = max(min_bet, min(min_bet * MAX_BET_MULT, cap) if cap else min_bet * MAX_BET_MULT)
        self.max_players = max_players
        self.seats: list[Seat | None] = [None] * max_players
        self.phase = "betting"        # betting | dealing | deciding | showdown | settle | closed
        self.board: list[Card] = []   # all five, dealt with the hand; `shown` of them are face up
        self.shown = 0
        self.dealer: list[Card] = []
        self.dealer_up = False
        self.dealer_score = None
        self.round_double = False     # this round's AA Bonus pays double (the switch as it was at the deal)
        self.deadline = 0.0           # the betting countdown, then the decision's
        self.round_no = 0
        self.log: list[str] = []
        self.result = ""
        self.event: dict = {}
        self.seq = 0
        self.lock = asyncio.Lock()
        self.token = 0                # bumped to cancel the running timer
        self.timer: asyncio.Task | None = None
        self.flow: asyncio.Task | None = None

    @property
    def db(self):
        return self.room.hub.server.db

    @property
    def guild_id(self) -> int:
        return self.room.guild_id

    # ---------------------------------------------------------------- helpers
    def seated(self) -> list[tuple[int, Seat]]:
        return [(i, s) for i, s in enumerate(self.seats) if s is not None]

    def playing(self) -> list[tuple[int, Seat]]:
        return [(i, s) for i, s in self.seated() if s.hole]

    def seat_of(self, user_id: int) -> Seat | None:
        return next((s for _, s in self.seated() if s.user_id == user_id), None)

    def index_of(self, seat: Seat) -> int:
        return self.seats.index(seat)

    def note(self, text: str) -> None:
        self.log.append(text)
        self.log = self.log[-LOG_KEEP:]

    def spawn(self, coro) -> None:
        self.flow = asyncio.create_task(self._guarded(coro))

    async def _guarded(self, coro) -> None:
        try:
            await coro
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Easy Hold'em (Activity): round %s at table %s failed; refunding its bets", self.round_no,
                          self.id)
            async with self.lock:
                await self.recover()

    async def recover(self) -> None:
        """Something went wrong mid-round: every unpaid bet goes back and betting opens again."""
        for _, s in self.seated():
            if s.wager and not s.wager.settled:
                await s.wager.refund()
            self.reset_seat(s)
            await self.room.push_me(s.user_id)
        self.clear_cards()
        self.phase, self.deadline = "betting", 0
        self.note("Something went wrong, so this round's bets were refunded")
        await self.push({"kind": "clear"})

    @staticmethod
    def reset_seat(s: Seat) -> None:
        s.wager = None
        s.ante = s.aa = s.call = s.won = 0
        s.ready, s.hole, s.decision, s.result = False, [], "", None
        s.aa_name, s.aa_mult, s.aa_back = "", 0, 0

    def clear_cards(self) -> None:
        self.board, self.shown, self.dealer, self.dealer_up, self.dealer_score = [], 0, [], False, None
        self.result = ""

    # ---------------------------------------------------------------- what the page sees
    def summary(self) -> dict:
        return {"id": self.id, "name": self.name, "min_bet": self.min_bet, "max_bet": self.max_bet,
                "seated": len(self.seated()), "max": self.max_players, "phase": self.phase, "round": self.round_no,
                "players": [s.name for _, s in self.seated()]}

    def view(self, user_id: int) -> dict:
        showdown = self.phase in ("showdown", "settle") and self.dealer_up
        board = self.board[:self.shown]
        seats = []
        for s in self.seats:
            if s is None:
                seats.append(None)
                continue
            mine = s.user_id == user_id
            # your own cards always; the others' once the dealer shows, if they called
            open_ = mine or (showdown and s.decision == "call")
            hand = ""
            if s.hole and open_ and len(board) >= 3:
                hand = E.name(E.best_hand(s.hole + board)[0])
            r = s.result if self.phase == "settle" else None
            seats.append({
                "id": str(s.user_id), "name": s.name, "avatar": s.avatar,
                "online": s.user_id in self.room.viewers, "ready": s.ready, "leaving": s.leaving,
                "ante": s.ante, "aa": s.aa, "call": s.call, "in_hand": bool(s.hole),
                "cards": cards(s.hole) if open_ else [None] * len(s.hole),
                "decision": s.decision,
                "hand": hand,
                "aa_win": {"name": s.aa_name, "mult": s.aa_mult, "payout": s.aa_back} if s.aa_name else None,
                "result": {"outcome": r.outcome, "mult": r.mult, "ante_back": r.ante_back, "call_back": r.call_back,
                           "best": cards(r.player_cards) if r.outcome != "fold" else []} if r else None,
                "won": s.won if self.phase == "settle" else 0, "streak": s.streak,
                "last_ante": s.last_ante, "last_aa": s.last_aa})
        dealer = {"cards": cards(self.dealer) if self.dealer_up else [None] * len(self.dealer), "hand": "",
                  "qualifies": None, "best": []}
        if self.dealer_up and self.dealer_score:
            score, best = self.dealer_score
            dealer.update(hand=E.name(score), words=E.describe(score), qualifies=E.qualifies(score), best=cards(best))
        mine = [i for i, s in self.seated() if s.user_id == user_id]
        out = {"type": "table", "id": self.id, "name": self.name, "host": str(self.host_id),
               "min_bet": self.min_bet, "max_bet": self.max_bet, "max": self.max_players, "phase": self.phase,
               "round": self.round_no, "seats": seats, "dealer": dealer, "board": cards(board),
               "deadline": int(self.deadline * 1000), "you": mine[0] if mine else -1,
               "log": self.log[-LOG_SENT:], "result": self.result, "event": self.event, "seq": self.seq,
               "bet_time": BET_TIME, "decide_time": DECIDE_TIME, "aa_on": self.room.aa_on,
               "double": self.round_double if self.dealer else self.room.double_side}
        me = self.seats[mine[0]] if mine else None
        if me and me.hole and self.phase == "deciding" and not me.decision and len(board) >= 3:
            move, why = E.advice(me.hole, board[:3])
            out["advice"] = {"move": move, "why": why}
            out["to_call"] = me.ante * E.CALL_MULT
        return out

    async def push(self, event: dict | None = None) -> None:
        self.seq += 1
        self.event = event or {}
        await self.room.push_table(self)
        await self.room.push_room()

    # ---------------------------------------------------------------- seating
    async def add_player(self, user_id: int, name: str, avatar: bool, spot) -> None:
        if self.phase == "closed":
            raise Rejected("This table is closed.")
        if self.seat_of(user_id):
            raise Rejected("You're already sitting at this table.")
        other = self.room.table_of(user_id)
        if other and other is not self:
            raise Rejected("You're already sitting at another table. Leave it first.")
        free = [i for i, s in enumerate(self.seats) if s is None]
        if not free:
            raise Rejected("This table is full.")
        if spot is None:
            spot = free[len(free) // 2]
        if not isinstance(spot, int) or isinstance(spot, bool) or spot not in free:
            raise Rejected("That seat is taken.")
        self.seats[spot] = Seat(user_id, name, avatar)
        self.note(f"{name} sat down")
        await self.room.push_me(user_id)

    async def remove(self, seat: Seat, reason: str = "") -> None:
        """Takes a player off the table (any bet that isn't in play yet goes back to them)."""
        if seat.wager and not seat.wager.settled:
            await seat.wager.refund()
        seat.wager = None
        self.seats[self.index_of(seat)] = None
        self.note(reason or f"{seat.name} left")
        if seat.user_id == self.host_id and self.seated():
            self.host_id = self.seated()[0][1].user_id
        await self.room.push_me(seat.user_id)
        log.info("Easy Hold'em (Activity): user %s left table %s", seat.user_id, self.id)

    async def request_leave(self, seat: Seat) -> str:
        if seat.hole and self.phase not in ("betting", "settle"):
            seat.leaving = True
            if self.phase == "deciding" and not seat.decision:
                await self.decide(seat, "fold", note=f"{seat.name} folds and leaves")
            else:
                await self.push()
            return "You'll leave the table once this round is paid."
        await self.remove(seat)
        if not self.seated():
            await self.close()
        else:
            if self.phase == "betting":
                self.check_bets_left()
                if not await self.maybe_start():
                    await self.push()
            else:
                await self.push()
        return "You left the table."

    async def cancel_leave(self, seat: Seat) -> str:
        if not seat.leaving:
            raise Rejected("You're not leaving this table.")
        seat.leaving, seat.timeouts = False, 0
        self.note(f"{seat.name} stays at the table")
        await self.push()
        return "You're staying at the table."

    # ---------------------------------------------------------------- betting
    def check_bets_left(self) -> None:
        if self.phase == "betting" and not any(s.ante for _, s in self.seated()):
            self.token += 1
            self.deadline = 0

    async def place_bets(self, seat: Seat, adds: dict[str, int]) -> None:
        """Puts chips on the ante and/or the AA Bonus ({"ante": 100, "aa": 50}), all at once."""
        if self.phase != "betting":
            raise Rejected("Bets are closed. Wait for the next round.")
        if seat.leaving:
            raise Rejected("You're leaving this table.")
        if any(k not in ("ante", "aa") or not isinstance(v, int) or isinstance(v, bool) or v < 0
               for k, v in adds.items()):
            raise Rejected("Invalid bet.")
        ante = adds.get("ante", 0)
        if ante:
            if seat.ante + ante < self.min_bet:
                raise Rejected(f"The minimum ante at this table is {self.min_bet:,}.")
            ante = min(ante, self.max_bet - seat.ante)
            if ante <= 0:
                raise Rejected(f"The maximum ante at this table is {self.max_bet:,}.")
        new_ante = seat.ante + ante
        aa = adds.get("aa", 0)
        if aa:
            if not self.room.aa_on:
                raise Rejected("The AA Bonus is switched off on this server.")
            if new_ante < self.min_bet:
                raise Rejected("Put your ante down first: the AA Bonus goes with it.")
            aa = max(0, min(aa, new_ante - seat.aa))   # at most the ante
            if not aa and len(adds) == 1:
                raise Rejected(f"The AA Bonus can't be more than your ante ({new_ante:,}).")
        amount = ante + aa
        if amount <= 0:
            return
        if seat.wager is None:
            wager = await Wager.create(self.db, self.guild_id, seat.user_id, amount, GAME)
            if wager is None:
                raise Rejected("You don't have enough credits for that.")
            seat.wager = wager
        elif not await seat.wager.add_stake(amount):
            raise Rejected("You don't have enough credits for that.")
        seat.ante, seat.aa = new_ante, seat.aa + aa
        seat.sat_out = 0
        if not self.deadline:
            self.start_bet_timer()
        await self.push({"kind": "bet", "seat": self.index_of(seat), "amounts": {"ante": ante, "aa": aa}})
        await self.room.push_me(seat.user_id)

    async def clear_bet(self, seat: Seat) -> None:
        if self.phase != "betting":
            raise Rejected("Bets are closed. Wait for the next round.")
        if not seat.ante and not seat.aa:
            return
        if seat.wager:
            await seat.wager.refund()
        amounts = {"ante": seat.ante, "aa": seat.aa}
        self.reset_seat(seat)
        self.check_bets_left()
        await self.push({"kind": "unbet", "seat": self.index_of(seat), "amounts": amounts})
        await self.room.push_me(seat.user_id)

    async def set_ready(self, seat: Seat) -> None:
        if self.phase != "betting":
            raise Rejected("The cards are already out.")
        if seat.ante < self.min_bet:
            raise Rejected("Put your ante down first.")
        seat.ready = True
        if not await self.maybe_start():
            await self.push()

    async def maybe_start(self) -> bool:
        active = [s for _, s in self.seated() if not s.leaving]
        if self.phase == "betting" and any(s.ante for s in active) and all(s.ready for s in active):
            self.begin_round()
            return True
        return False

    def start_bet_timer(self) -> None:
        self.token += 1
        self.deadline = time.time() + BET_TIME
        if self.timer and self.timer is not asyncio.current_task():
            self.timer.cancel()
        self.timer = asyncio.create_task(self._bet_timeout(self.token))

    async def _bet_timeout(self, token: int) -> None:
        await asyncio.sleep(BET_TIME)
        async with self.lock:
            if token != self.token or self.phase != "betting":
                return
            if any(s.ante for _, s in self.seated()):
                self.begin_round()
            else:
                self.deadline = 0
                await self.push()

    def begin_round(self) -> None:
        self.token += 1
        self.phase = "dealing"
        self.deadline = 0
        self.spawn(self.round_flow())

    # ---------------------------------------------------------------- the round
    async def round_flow(self) -> None:
        async with self.lock:
            for _, s in self.seated():
                if s.ante:
                    s.last_ante, s.last_aa, s.ready, s.won, s.sat_out = s.ante, s.aa, False, 0, 0
                    continue
                s.sat_out += 1
                offline = s.offline_since is not None and time.time() - s.offline_since > OFFLINE_GRACE
                if s.leaving or s.sat_out >= SIT_OUT_LIMIT or offline:
                    await self.remove(s, f"{s.name} was taken off the table (no bets)")
            players = [(i, s) for i, s in self.seated() if s.ante]
            if not players:
                self.phase = "betting"
                if not self.seated():
                    await self.close()
                else:
                    await self.push()
                return
            self.round_no += 1
            self.result = ""
            await self.push({"kind": "closed"})
        await asyncio.sleep(CLOSE_PAUSE)
        async with self.lock:
            deck = new_deck()
            players = [(i, s) for i, s in self.seated() if s.ante]
            for _, s in players:
                s.hole = [deck.pop()]
            first_dealer = deck.pop()
            for _, s in players:
                s.hole.append(deck.pop())
            self.dealer = [first_dealer, deck.pop()]
            self.board = [deck.pop() for _ in range(5)]
            self.shown = 3
            self.round_double = self.room.double_side   # switching it now changes the next round, not this one
            self.phase = "dealing"
            self.note(f"— Round #{self.round_no} — the flop: {' '.join(str(c) for c in self.board[:3])}")
            await self.push({"kind": "deal", "round": self.round_no})
            dealt = 2 * len(players) + 2
        await asyncio.sleep(DEAL_EACH * dealt + FLOP_PAUSE)
        async with self.lock:
            pause = await self.settle_aa()
        if pause:
            await asyncio.sleep(pause)
        async with self.lock:
            for _, s in self.playing():
                if s.leaving:
                    s.decision = "fold"
            self.phase = "deciding"
            self.deadline = time.time() + DECIDE_TIME
            self.token += 1
            self.timer = asyncio.create_task(self._decide_timeout(self.token))
            await self.push({"kind": "decide"})
            await self.maybe_showdown()

    async def settle_aa(self) -> float:
        """The AA Bonus is decided by each player's two cards and the flop. Wins are paid with the round (one escrow
        per player); the page shows them now. Returns how long the page needs to show them (0 when nobody had one)."""
        results = []
        for i, s in self.playing():
            if not s.aa:
                continue
            hit, mult = E.aa_bonus(s.hole, self.board[:3])
            s.aa_name, s.aa_mult = hit or "", mult
            s.aa_back = E.aa_payout(s.aa, mult, self.round_double)
            results.append({"seat": i, "stake": s.aa, "win": bool(hit), "name": hit or "", "mult": mult,
                            "payout": s.aa_back, "double": self.round_double})
            if hit:
                self.note(f"{s.name}: AA Bonus, {hit} {mult}:1{', paid double' if self.round_double else ''}"
                          f" (+{s.aa_back - s.aa:,})")
        if not results:
            return 0
        await self.push({"kind": "side", "results": results})
        return SIDE_PAUSE + (SIDE_DOUBLE_PAUSE if any(r["win"] and r["double"] for r in results) else 0)

    async def _decide_timeout(self, token: int) -> None:
        await asyncio.sleep(DECIDE_TIME)
        async with self.lock:
            if token != self.token or self.phase != "deciding":
                return
            for _, s in self.playing():
                if not s.decision:
                    s.decision = "fold"
                    s.timeouts += 1
                    self.note(f"{s.name} ran out of time and folds")
                    if s.timeouts >= MAX_TIMEOUTS:
                        s.leaving = True
                        self.note(f"{s.name} will be taken off the table (inactive)")
            await self.maybe_showdown(timeout=True)

    async def act(self, seat: Seat, action: str) -> None:
        if self.phase != "deciding" or not seat.hole:
            raise Rejected("You can only call or fold after the flop.")
        if seat.decision:
            raise Rejected("You've already decided this hand.")
        await self.decide(seat, action)

    async def decide(self, seat: Seat, action: str, note: str = "") -> None:
        i = self.index_of(seat)
        if action == "call":
            extra = seat.ante * E.CALL_MULT
            if not seat.wager or not await seat.wager.add_stake(extra):
                raise Rejected(f"You need {extra:,} to call. You can still fold.")
            seat.call = extra
            seat.decision = "call"
            self.note(note or f"{seat.name} calls {extra:,}")
            await self.room.push_me(seat.user_id)
        else:
            seat.decision = "fold"
            self.note(note or f"{seat.name} folds")
        seat.timeouts = 0
        await self.push({"kind": "act", "seat": i, "action": seat.decision})
        await self.maybe_showdown()

    async def maybe_showdown(self, timeout: bool = False) -> None:
        if self.phase == "deciding" and all(s.decision for _, s in self.playing()):
            self.token += 1
            self.deadline = 0
            self.phase = "showdown"
            if timeout:
                await self.push({"kind": "timeout"})
            self.spawn(self.showdown_flow())

    async def showdown_flow(self) -> None:
        quick = not any(s.decision == "call" for _, s in self.playing())
        for k in (3, 4):
            async with self.lock:
                self.shown = k + 1
                await self.push({"kind": "street", "card": k})
            await asyncio.sleep(FOLDED_PAUSE if quick else STREET_PAUSE)
        async with self.lock:
            self.dealer_up = True
            self.dealer_score = E.best_hand(self.dealer + self.board)
            score = self.dealer_score[0]
            self.note(f"Dealer shows {self.dealer[0]} {self.dealer[1]}: {E.describe(score)}"
                      + ("" if E.qualifies(score) else ", doesn't qualify"))
            await self.push({"kind": "reveal"})
        await asyncio.sleep(FOLDED_PAUSE if quick else REVEAL_PAUSE)
        async with self.lock:
            await self.settle()
        await asyncio.sleep(SETTLE_PAUSE)
        async with self.lock:
            await self.clear_round()

    async def settle(self) -> None:
        payouts, lines = [], []
        for i, s in self.playing():
            r = s.result = E.Result(s.ante, s.decision == "call", s.hole, self.board, self.dealer)
            total = r.back + s.aa_back
            main_net = r.back - s.ante - r.call
            if main_net > 0:
                s.streak += 1
                await self.db.record_streak(self.guild_id, s.user_id, GAME, s.streak)
            elif main_net < 0:
                s.streak = 0
            if s.wager and not s.wager.settled:
                await s.wager.settle(total)
            s.wager = None
            s.won = total
            payouts.append({"seat": i, "outcome": r.outcome, "ante_back": r.ante_back, "call_back": r.call_back,
                            "aa_back": s.aa_back, "total": total, "staked": s.staked})
            net = total - s.staked
            lines.append(f"{s.name} {'+' if net > 0 else ''}{net:,}" if net else f"{s.name} gets their bets back")
            await self.room.push_me(s.user_id)
        score = self.dealer_score[0]
        self.result = f"Dealer has {E.describe(score)}" + ("" if E.qualifies(score) else ", doesn't qualify")
        self.note(f"{self.result} · " + " · ".join(lines))
        self.phase = "settle"
        await self.push({"kind": "settle", "payouts": payouts})

    async def clear_round(self) -> None:
        for _, s in self.seated():
            self.reset_seat(s)
            if s.leaving:
                await self.remove(s)
        self.clear_cards()
        self.phase = "betting"
        self.deadline = 0
        if not self.seated():
            await self.close()
            return
        await self.push({"kind": "clear"})

    async def drop_if_away(self, user_id: int) -> None:
        s = self.seat_of(user_id)
        if not s or s.hole or s.ante or s.offline_since is None or time.time() - s.offline_since < OFFLINE_GRACE:
            return
        await self.remove(s, f"{s.name} left (away)")
        if not self.seated():
            await self.close()
        else:
            self.check_bets_left()
            if not await self.maybe_start():
                await self.push()

    async def close(self) -> None:
        self.phase = "closed"
        self.token += 1
        for task in (self.timer, self.flow):
            if task and task is not asyncio.current_task():
                task.cancel()
        for _, s in self.seated():
            await self.remove(s)
        self.room.tables.pop(self.id, None)
        for v in self.room.viewers.values():
            if v.watching == self.id:
                v.watching = None
        await self.room.push_room()
        for uid in list(self.room.viewers):
            await self.room.push_view(uid)


@dataclass
class Viewer:
    user_id: int
    name: str
    avatar: bool
    sockets: set = field(default_factory=set)
    watching: int | None = None


class Room:
    """The Easy Hold'em room of one server: its tables and everyone who has the page open."""

    def __init__(self, hub: "HoldemHub", guild_id: int):
        self.hub = hub
        self.guild_id = guild_id
        self.tables: dict[int, Table] = {}
        self.viewers: dict[int, Viewer] = {}
        self.chats: dict[int, list[float]] = {}     # user id -> when they last chatted (kept when they reopen the page)
        self.tasks: set[asyncio.Task] = set()
        self.next_id = 1
        self.aa_on = True
        self.double_side = False

    def table_of(self, user_id: int) -> Table | None:
        return next((t for t in self.tables.values() if t.seat_of(user_id)), None)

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

    def room_state(self) -> dict:
        players = []
        for v in self.viewers.values():
            seated = self.table_of(v.user_id)
            players.append({"id": str(v.user_id), "name": v.name, "avatar": v.avatar,
                            "table": seated.id if seated else None, "seated": bool(seated)})
        return {"type": "room", "tables": [t.summary() for t in self.tables.values()], "players": players,
                "aa_on": self.aa_on, "double_side": self.double_side}

    async def push_room(self) -> None:
        state = self.room_state()
        await asyncio.gather(*(self.to_user(uid, state) for uid in list(self.viewers)))

    async def push_table(self, table: Table) -> None:
        watchers = [uid for uid, v in self.viewers.items() if v.watching == table.id]
        await asyncio.gather(*(self.to_user(uid, table.view(uid)) for uid in watchers))

    async def push_view(self, user_id: int) -> None:
        v = self.viewers.get(user_id)
        if v is None:
            return
        t = self.tables.get(v.watching) if v.watching is not None else None
        await self.to_user(user_id, t.view(user_id) if t else {"type": "table", "id": None})

    async def push_me(self, user_id: int) -> None:
        if user_id in self.viewers:
            balance = await self.hub.server.db.get_balance(self.guild_id, user_id)
            s = self.hub.server.settings
            await self.to_user(user_id, {"type": "me", "balance": balance, "min_bets": min_bets(s, balance),
                                         "next_unlock": next_unlock(s, balance)})

    async def handle(self, v: Viewer, msg: dict) -> None:
        kind = msg.get("type")
        if kind == "create":
            min_bet, max_players = bignum.json_int(msg.get("min_bet")), msg.get("max_players", 5)
            if min_bet is None or not isinstance(max_players, int) or isinstance(max_players, bool):
                raise Rejected("Invalid table settings.")
            s = self.hub.server.settings
            if min_bet not in min_bets(s, await self.hub.server.db.get_balance(self.guild_id, v.user_id)):
                if min_bet > MIN_BETS[-1]:
                    raise Rejected(f"A table with a {bignum.short(min_bet)} minimum opens once your balance is "
                                   f"{bignum.short(min_bet * config.BLACKJACK_TABLE_UNLOCK)} or more.")
                raise Rejected("Pick one of the minimum antes on the list.")
            if not 1 <= max_players <= MAX_SEATS:
                raise Rejected(f"A table has 1 to {MAX_SEATS} seats.")
            if self.table_of(v.user_id):
                raise Rejected("You're already sitting at a table. Leave it first.")
            if len(self.tables) >= MAX_TABLES:
                raise Rejected("This server has the most Easy Hold'em tables it can have open. Join one of them.")
            t = Table(self, self.next_id, v.user_id, v.name, min_bet, max_players)
            self.next_id += 1
            self.tables[t.id] = t      # before sitting down, so opening one on a second device sees this table
            async with t.lock:
                await t.add_player(v.user_id, v.name, v.avatar, max_players // 2)
                v.watching = t.id
                await t.push()
            log.info("Easy Hold'em (Activity): user %s opened table %s (antes %s-%s, %s seats) in guild %s",
                     v.user_id, t.id, f"{t.min_bet:,}", f"{t.max_bet:,}", max_players, self.guild_id)
        elif kind == "watch":
            tid = msg.get("table")
            seated = self.table_of(v.user_id)
            if seated and tid != seated.id:
                raise Rejected("You're sitting at a table. Leave it before looking at another one.")
            if tid is not None and tid not in self.tables:
                raise Rejected("That table is gone.")
            v.watching = tid
            await self.push_view(v.user_id)
            await self.push_room()
        elif kind == "chat":
            await self.chat(v, msg.get("id"), msg.get("text"))
        elif kind in ("sit", "leave", "stay", "bet", "clear", "rebet", "double_bet", "ready", "act"):
            t = self.tables.get(v.watching) if v.watching is not None else None
            if t is None:
                raise Rejected("Open a table first.")
            async with t.lock:
                if kind == "sit":
                    await t.add_player(v.user_id, v.name, v.avatar, msg.get("seat"))
                    await t.push({"kind": "sit"})
                    return
                seat = t.seat_of(v.user_id)
                if not seat:
                    raise Rejected("You're not sitting at this table.")
                if kind == "leave":
                    await self.to_user(v.user_id, {"type": "notice", "message": await t.request_leave(seat)})
                elif kind == "stay":
                    await self.to_user(v.user_id, {"type": "notice", "message": await t.cancel_leave(seat)})
                elif kind == "bet":
                    amount, spot = bignum.json_int(msg.get("amount")), msg.get("spot", "ante")
                    if amount is None or amount <= 0 or spot not in ("ante", "aa"):
                        raise Rejected("Invalid bet.")
                    await t.place_bets(seat, {spot: amount})
                elif kind == "clear":
                    await t.clear_bet(seat)
                elif kind == "rebet":
                    if seat.ante or seat.aa:
                        raise Rejected("You already have a bet out. Clear it first, or use ×2.")
                    if not seat.last_ante:
                        raise Rejected("There's no bet to repeat yet.")
                    ante = min(max(seat.last_ante, t.min_bet), t.max_bet)
                    await t.place_bets(seat, {"ante": ante, **({"aa": min(seat.last_aa, ante)}
                                                               if seat.last_aa and self.aa_on else {})})
                elif kind == "double_bet":
                    if not seat.ante:
                        raise Rejected("Place a bet first.")
                    await t.place_bets(seat, {"ante": seat.ante, **({"aa": seat.aa} if seat.aa else {})})
                elif kind == "ready":
                    await t.set_ready(seat)
                else:
                    action = msg.get("action")
                    if action not in ("call", "fold"):
                        raise Rejected("Invalid action.")
                    await t.act(seat, action)

    async def chat(self, v: Viewer, chat_id, text=None) -> None:
        t = self.tables.get(v.watching) if v.watching is not None else None
        if t is None:
            raise Rejected("Open a table first.")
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
        seat = t.seat_of(v.user_id)
        data = {"type": "chat", "table": t.id, "from": str(v.user_id), "name": v.name,
                "seat": t.index_of(seat) if seat else -1}
        if text is not None:
            data["text"] = text
        else:
            data["id"] = chat_id
        watchers = [uid for uid, w in self.viewers.items() if w.watching == t.id]
        await asyncio.gather(*(self.to_user(uid, data) for uid in watchers))

    def set_online(self, user_id: int, online: bool) -> None:
        t = self.table_of(user_id)
        s = t.seat_of(user_id) if t else None
        if not s:
            return
        s.offline_since = since = None if online else time.time()
        if not online:
            task = asyncio.create_task(self._drop_later(t, user_id, since))
            self.tasks.add(task)
            task.add_done_callback(self.tasks.discard)

    async def _drop_later(self, t: Table, user_id: int, since: float) -> None:
        """Frees the seat of someone who stays away: after a while, or once the round they're in is over."""
        await asyncio.sleep(OFFLINE_GRACE + 1)
        while t.id in self.tables:
            s = t.seat_of(user_id)
            if s is None or s.offline_since != since:
                return
            async with t.lock:
                if t.phase == "closed":
                    return
                await t.drop_if_away(user_id)
            await asyncio.sleep(AWAY_RECHECK)


class HoldemHub:
    def __init__(self, server):
        self.server = server          # activity.server.ActivityServer
        self.rooms: dict[int, Room] = {}

    async def stop(self) -> None:
        """Bot shutdown: stops the tables. Bets that are out stay in escrow and are refunded when the bot starts."""
        for room in self.rooms.values():
            for t in room.tables.values():
                for task in (t.timer, t.flow):
                    if task:
                        task.cancel()

    async def set_setting(self, guild_id: int, key: str, value) -> None:
        """The admin panel switched holdem_aa_bonus or holdem_double_side (it's already saved). Everyone on the page
        sees it straight away. Double side bets pay from the next deal; with the AA Bonus switched off, side bets
        already on the felt for the coming round stay (the next round can't take new ones)."""
        room = self.rooms.get(guild_id)
        if room is None:
            return            # nobody has opened Easy Hold'em yet: the room reads the settings when it opens
        if key == AA_SETTING:
            room.aa_on = bool(value)
        elif key == DOUBLE_SETTING:
            room.double_side = bool(value)
        else:
            return
        log.info("Easy Hold'em (Activity): %s %s in %s", key, "on" if value else "off", guild_id)
        await asyncio.gather(*(room.to_user(uid, {"type": "settings", "aa_on": room.aa_on,
                                                  "double_side": room.double_side}) for uid in list(room.viewers)))
        await room.push_room()
        for t in list(room.tables.values()):
            await room.push_table(t)

    def welcome(self, user_id: int) -> dict:
        s = self.server.settings
        self.server.voice.wake()
        return {"type": "welcome", "you": str(user_id), "min_bet": s.min_bet, "max_bet": s.max_bet,
                "min_bets": min_bets(s), "bet_time": BET_TIME, "decide_time": DECIDE_TIME, "max_tables": MAX_TABLES,
                "max_seats": MAX_SEATS, "max_mult": MAX_BET_MULT, "call_mult": E.CALL_MULT,
                "qualify": E.QUALIFY_PAIR,
                "ante_pays": [[E.NAMES[k], v] for k, v in sorted(E.ANTE_PAYS.items(), reverse=True)],
                "aa_pays": [[E.NAMES[k], v] for k, v in sorted(E.AA_PAYS.items(), reverse=True)]
                + [[E.AA_NAMES["aces"], E.AA_ACES]],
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
            session, guild_id, member, problem = await self.server.admit(hello, ws, "holdem")
            if problem:
                await refuse(ws, problem)
                return ws
            room = self.rooms.get(guild_id)
            if room is None:
                room = self.rooms[guild_id] = Room(self, guild_id)
                room.aa_on = bool(await self.server.db.get_setting(guild_id, AA_SETTING, True))
                room.double_side = bool(await self.server.db.get_setting(guild_id, DOUBLE_SETTING, False))
            viewer = room.viewers.get(session.user_id)
            if viewer is None:
                viewer = room.viewers[session.user_id] = Viewer(session.user_id, member["name"],
                                                                bool(member.get("avatar_url")))
            if member.get("avatar_url"):
                self.server.avatars[session.user_id] = member["avatar_url"]
            viewer.sockets.add(ws)
            room.set_online(session.user_id, True)
            seated = room.table_of(session.user_id)
            if seated:
                viewer.watching = seated.id
            await room.send(ws, self.welcome(session.user_id))
            await room.push_me(session.user_id)
            await room.push_room()
            await room.push_view(session.user_id)
            if seated:
                await room.push_table(seated)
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
                    log.exception("Easy Hold'em (Activity): error handling %r from %s", msg.data[:200],
                                  viewer.user_id)
                    await room.send(ws, {"type": "error", "message": "Something went wrong with that."})
        except (asyncio.TimeoutError, ValueError, TypeError):
            pass
        finally:
            if viewer is not None and room is not None:
                viewer.sockets.discard(ws)
                if not viewer.sockets:
                    room.viewers.pop(viewer.user_id, None)
                    room.set_online(viewer.user_id, False)
                await room.push_room()
                for t in list(room.tables.values()):
                    if t.seat_of(viewer.user_id):
                        await room.push_table(t)
        return ws
