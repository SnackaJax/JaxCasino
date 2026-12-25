"""Bet parsing, formatting and the Wager helper every game uses to take and pay out bets."""
import logging
import math
import re

import discord

import config
from utils.bignum import credits_text, div_floor, mul_ceil, parse_decimal
from utils.checks import in_gambling_channel
from utils.crux import blocked_by_crux

log = logging.getLogger("jaxcasino.bets")


def fmt(amount: int) -> str:
    return f"**{credits_text(amount)}** {config.COIN}"


def buy_limit_note() -> str:
    """The sentence a slot's paytable adds about BUY_MAX_BET (empty when buys have no limit)."""
    return f" Bonus buys go up to a bet of {fmt(config.BUY_MAX_BET)}." if config.BUY_MAX_BET else ""


def fmt_mult(mult: float) -> str:
    return f"{mult:,.2f}x"


class BetError(Exception):
    pass


def parse_amount(raw: str, balance: int) -> int:
    """Parses '500', '1,000', '2.5k', '1m', '1.2b', '3.4t', bigger shortcuts ('5qa', '2qi', ... see
    bignum.SUFFIXES), 'half', 'quarter', a fraction of the balance ('1/4', '2/3') or 'all'. Exact at any size (no
    float in between)."""
    s = str(raw).strip().lower().replace("_", "").replace(" ", "")
    if s in ("all", "max", "allin", "all-in"):
        return balance
    if s == "half":
        return balance // 2
    if s == "quarter":
        return balance // 4
    raw = str(raw).strip()
    part = re.fullmatch(r"(\d{1,9})\s*/\s*(\d{1,9})", raw)     # on raw: without its spaces, "1 1/12" would be 11/12
    if part:
        top, bottom = int(part[1]), int(part[2])
        if not 0 < top <= bottom:
            raise BetError(f"`{raw}` isn't a part of your credits. Use a fraction like `1/4` or `2/3`.")
        return balance * top // bottom
    value = parse_decimal(s)
    if len(raw) > 50:        # it's repeated in the refusal, and Discord has a limit
        raw = raw[:50] + "…"
    if value is None:
        if s.startswith("-"):
            raise BetError("The amount must be a positive number.")
        raise BetError(f"`{raw}` is not a valid amount. Enter any whole number (like `1234`), "
                       f"or a shortcut: `2.5k`, `1m`, `1.2b`, `3.4t`, `half`, `quarter`, `1/3`, `all`.")
    if value <= 0:
        raise BetError("The amount must be a positive number.")
    if value != value.to_integral_value():
        raise BetError(f"`{raw}` isn't a whole number of credits.")
    return int(value)


def tag(user: discord.abc.User) -> dict:
    """Message kwargs that mention the player who started a game, so their game message is highlighted for them."""
    return {"content": user.mention, "allowed_mentions": discord.AllowedMentions(users=[user], roles=False, everyone=False)}


async def send_error(interaction: discord.Interaction, message: str) -> None:
    embed = discord.Embed(description=f"❌ {message}", color=discord.Color.red())
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=embed, ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed, ephemeral=True)
    except discord.NotFound as e:
        if e.code != 10062:       # 10062: Discord dropped the command because the answer came too late. No bet was
            raise                 # taken, and Discord already told the player that the bot didn't respond.
        log.info("Too late for Discord, so %s didn't see: %s", interaction.user.id, message)


class Wager:
    """Credits taken from a player for a game. The stake is escrowed until `settle` is called,
    so a bot restart mid-game refunds it instead of losing it."""

    def __init__(self, db, guild_id: int, user_id: int, stake: int, game: str, escrow_id: int):
        self.db = db
        self.guild_id = guild_id
        self.user_id = user_id
        self.stake = stake
        self.game = game
        self.escrow_id = escrow_id
        self.settled = False
        self.payout = 0
        self.balance_after: int | None = None
        self.channel = None  # where to offer a restart if this game leaves the player broke
        self.bet = stake     # the bet the game's pays are multiples of (a bonus buy's stake is its price x this)

    @classmethod
    async def create(cls, db, guild_id: int, user_id: int, amount: int, game: str,
                     channel=None) -> "Wager | None":
        escrow_id = await db.take_stake(guild_id, user_id, amount, game)
        if escrow_id is None:
            return None
        log.debug("%s: user %s bet %s (escrow #%s)", game, user_id, f"{amount:,}", escrow_id)
        wager = cls(db, guild_id, user_id, amount, game, escrow_id)
        wager.channel = channel
        return wager

    async def add_stake(self, extra: int) -> bool:
        """Takes extra credits (blackjack double/split). Returns False if the player can't afford it."""
        if self.settled or not await self.db.raise_stake(self.escrow_id, self.guild_id, self.user_id, extra):
            return False
        self.stake += extra
        log.debug("%s: user %s added %s, stake now %s", self.game, self.user_id, f"{extra:,}", f"{self.stake:,}")
        return True

    async def settle(self, payout: int, record: bool = True) -> int | None:
        """Pays out `payout` (total returned, including the stake if won). Safe to call twice."""
        if self.settled:
            return None
        self.settled = True
        self.payout = max(0, int(payout))
        self.balance_after = await self.db.settle_escrow(
            self.escrow_id, self.guild_id, self.user_id, self.payout
        )
        if record:
            await self.db.record_game(self.guild_id, self.user_id, self.stake, self.payout, self.game)
        log.info("%s: user %s %s stake %s, paid %s, balance %s", self.game, self.user_id,
                 "settled" if record else "refunded", f"{credits_text(self.stake)}", f"{credits_text(self.payout)}",
                 f"{credits_text(self.balance_after)}")
        if record and self.balance_after < config.MIN_BET:
            from utils.restart import offer_later
            offer_later(self.channel, self.db, self.guild_id, self.user_id)
        return self.balance_after

    async def refund(self) -> int | None:
        return await self.settle(self.stake, record=False)


async def take_bet(interaction: discord.Interaction, raw: str, game: str, price: float = 1,
                   what: str = "") -> Wager | None:
    """Validates and takes a bet from the user. Sends an error and returns None if it fails.
    price: a bonus buy costs this many times the bet (rounded up); `half`, `1/4` and `all` then go by the biggest bet
    the player can buy it at. `what` names the buy in the error. The bet itself is kept as `wager.bet`."""
    # "Deal again", "Spin again" and the like don't go through the checks of the commands themselves
    if await blocked_by_crux(interaction):
        return None
    if not await in_gambling_channel(interaction):
        await send_error(interaction, "Games can't be played in this channel (any more).")
        return None
    db = interaction.client.db
    gid, uid = interaction.guild_id, interaction.user.id
    balance = await db.get_balance(gid, uid)
    if balance < config.MIN_BET:
        from utils.restart import send_panel
        await send_panel(interaction)
        return None
    try:
        # a buy's `half`, `1/4` and `all` are of the biggest bet it can be bought at (affordable, and BUY_MAX_BET at most)
        amount = parse_amount(raw, balance if price == 1 else
                              min(div_floor(balance, price), config.BUY_MAX_BET or balance))
    except BetError as e:
        await send_error(interaction, str(e))
        return None
    if amount < config.MIN_BET:
        await send_error(interaction, f"The minimum bet is {fmt(config.MIN_BET)}.")
        return None
    if config.MAX_BET and amount > config.MAX_BET:
        await send_error(interaction, f"The maximum bet is {fmt(config.MAX_BET)}.")
        return None
    if price != 1 and config.BUY_MAX_BET and amount > config.BUY_MAX_BET:
        await send_error(interaction, f"Bonus buys go up to a bet of {fmt(config.BUY_MAX_BET)}.")
        return None
    stake = amount if price == 1 else mul_ceil(amount, price, eps=1e-9)
    wager = await Wager.create(db, gid, uid, stake, game, channel=interaction.channel)
    if wager is None:
        if price == 1:
            await send_error(interaction, f"You can't afford that. Your balance is {fmt(balance)}.")
        else:
            await send_error(interaction, f"You can't afford that: {what or 'the buy'} at a bet of {fmt(amount)} costs "
                                          f"{fmt(stake)} ({price:g}x). Your balance is {fmt(balance)}.")
    else:
        wager.bet = amount
        interaction.extras.setdefault(UNPOSTED, []).append(wager)
    return wager


# Bets taken during an interaction, kept on interaction.extras so the error handlers can refund them
# if the game never got posted (e.g. Discord's 3-second reply window ran out: "Unknown interaction").
UNPOSTED = "unposted_wagers"


def keep_bet(interaction: discord.Interaction, wager: Wager) -> None:
    """Marks a bet as placed for good, even if replying to the interaction fails later (e.g. a horse race
    bet: the race settles it)."""
    bets = interaction.extras.get(UNPOSTED, [])
    if wager in bets:
        bets.remove(wager)


async def refund_unposted(interaction: discord.Interaction) -> None:
    """Called by the error handlers. If the interaction was never answered, the player never saw the game,
    so nothing will ever settle its bet: refund it now instead of leaving it stuck until the next restart."""
    bets = interaction.extras.pop(UNPOSTED, [])
    if interaction.response.is_done():
        return
    for wager in bets:
        if wager.settled:
            continue
        try:
            bal = await wager.refund()
        except Exception:
            log.exception("%s: couldn't refund bet #%s of user %s", wager.game, wager.escrow_id, wager.user_id)
            continue
        log.warning("%s: game for user %s was never shown, refunded %s (escrow #%s)",
                    wager.game, wager.user_id, f"{credits_text(wager.stake)}", wager.escrow_id)
        if wager.channel is not None:
            try:
                await wager.channel.send(
                    f"<@{wager.user_id}>, your {wager.game} game couldn't start, so your bet of "
                    f"{fmt(wager.stake)} was refunded. Balance: {fmt(bal)}",
                    allowed_mentions=discord.AllowedMentions(users=[discord.Object(wager.user_id)],
                                                             roles=False, everyone=False))
            except discord.HTTPException:
                pass


def result_color(stake: int, payout: int) -> discord.Color:
    if payout > stake:
        return discord.Color.green()
    if payout == stake:
        return discord.Color.light_grey()
    return discord.Color.red()


def result_line(stake: int, payout: int, balance: int | None) -> str:
    diff = payout - stake
    if diff > 0:
        text = f"✅ You won {fmt(diff)}!"
    elif diff == 0:
        text = "➖ Push — your bet was returned."
    else:
        text = f"❌ You lost {fmt(-diff)}."
    if balance is not None:
        text += f"\nBalance: {fmt(balance)}"
    return text
