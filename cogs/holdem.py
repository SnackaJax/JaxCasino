"""Easy Hold'em in chat: /holdem, one player against the dealer (the rules are in utils/holdem_engine.py).

/holdem ante:<amount> aa_bonus:<amount> deals the player's two cards, the flop and the dealer's two cards face down,
as a picture of the table (utils/holdem_image.py). The buttons: Call (2x the ante more), Fold, and Advice (what the
simple strategy says, only to the player). After the call the turn, river and the dealer's cards come out in the same
message. Everything bet is one escrow (game "holdem"), so a restart mid-hand refunds it. A hand left alone for
TIMEOUT seconds is folded, like at a real table.

Per server (the admin panel's Game settings): holdem_aa_bonus (the side bet can be played, on by default) and
holdem_double_side (side bet wins are paid out, then doubled; the Activity's tables follow it too).
"""
import asyncio
import io
import logging

import discord
from discord import app_commands
from discord.ext import commands

from utils import holdem_engine as E
from utils.bignum import credits_text
from utils.cards import Card, show
from utils.checks import gambling_only
from utils.economy import BetError, Wager, fmt, parse_amount, result_color, result_line, send_error, tag, take_bet
from utils.holdem_image import render
from utils.views import OwnedView, answer_edit, game_message, post_game

log = logging.getLogger("jaxcasino.holdem")

GAME = "holdem"           # the game log's name (the Activity's tables use it too, so /stats adds them up)
TITLE = "♠ Easy Hold'em"
TIMEOUT = 120             # seconds to call or fold before the hand is folded
AA_SETTING = "holdem_aa_bonus"
DOUBLE_SETTING = "holdem_double_side"


def tup(cards: list[Card]) -> list[tuple[str, str]]:
    return [(c.rank_name, c.suit) for c in cards]


async def side_settings(db, guild_id: int) -> tuple[bool, bool]:
    """(the AA Bonus can be played, side bet wins pay double) on this server."""
    return (bool(await db.get_setting(guild_id, AA_SETTING, True)),
            bool(await db.get_setting(guild_id, DOUBLE_SETTING, False)))


class HoldemView(OwnedView):
    def __init__(self, wager: Wager, user: discord.abc.User, ante: int, aa: int, double: bool):
        super().__init__(user.id, timeout=TIMEOUT)
        self.wager = wager
        self.user = user
        self.ante = ante
        self.aa = aa
        self.double = double
        self.hole, self.board, self.dealer = E.deal()
        self.aa_name, self.aa_mult = E.aa_bonus(self.hole, self.board[:3]) if aa else (None, 0)
        self.aa_back = E.aa_payout(aa, self.aa_mult, double)
        self.result: E.Result | None = None
        self.summary = ""
        self.lock = asyncio.Lock()
        self.call_btn.label = f"Call {credits_text(ante * E.CALL_MULT)}"

    @property
    def finished(self) -> bool:
        return self.result is not None

    # ------------------------------------------------------------- what it looks like
    def picture(self) -> discord.File:
        if not self.finished:
            png = render(tup(self.hole), tup(self.board[:3]), [], dealer_hidden=True,
                         player_label=E.name(E.best_hand(self.hole + self.board[:3])[0]))
        else:
            r = self.result
            if r.outcome == "fold":
                banner, good = "You folded", False
            elif r.outcome == "lose":
                banner, good = f"Dealer wins with {E.describe(r.dealer)}", False
            elif r.outcome == "tie":
                banner, good = "A tie: your bets come back", None
            elif r.outcome == "no_qualify":
                banner, good = "The dealer doesn't qualify", True
            else:
                banner, good = f"You win with {E.describe(r.player)}", True
            lit = (r.dealer_cards if r.outcome == "lose" else r.player_cards) if r.outcome != "fold" else ()
            png = render(tup(self.hole), tup(self.board), tup(self.dealer), dealer_hidden=False,
                         player_label=r.player_name, dealer_label=r.dealer_name + ("" if r.qualifies else
                                                                                   ", doesn't qualify"),
                         banner=banner, banner_good=good, lit=tup(lit))
        return discord.File(io.BytesIO(png), filename="holdem.png")

    def embed(self) -> discord.Embed:
        e = discord.Embed(title=TITLE, color=discord.Color.dark_green())
        e.set_author(name=self.user.display_name, icon_url=self.user.display_avatar.url)
        bets = f"Ante {fmt(self.ante)}"
        if self.aa:
            bets += f" · AA Bonus {fmt(self.aa)}"
        if self.finished and self.result.called:
            bets += f" · Call {fmt(self.result.call)}"
        e.add_field(name="Your bets", value=bets, inline=False)
        if self.aa:
            if self.aa_mult:
                won = self.aa_back - self.aa
                e.add_field(name="AA Bonus", value=f"✅ **{self.aa_name}** pays {self.aa_mult}:1"
                            + (" · paid double" if self.double else "") + f" (+{fmt(won)})", inline=False)
            else:
                e.add_field(name="AA Bonus", value="❌ No pair of aces or better", inline=False)
        if not self.finished:
            e.add_field(name="Your move", value=f"Call for {fmt(self.ante * E.CALL_MULT)} more, or fold and lose the "
                        f"ante. Turn, river and the dealer's cards come out after you call.", inline=False)
            e.set_footer(text="The dealer qualifies with a pair of 4s or better · press Advice for a hint")
        else:
            e.color = result_color(self.wager.stake, self.wager.payout)
            e.add_field(name="Result", value=self.summary, inline=False)
            e.set_footer(text=f"Your cards {show(self.hole)} · board {show(self.board)} · dealer {show(self.dealer)}"
                         .replace("`", ""))
        e.set_image(url="attachment://holdem.png")
        return e

    async def finish(self, called: bool) -> None:
        if self.finished:
            return
        self.stop()
        r = self.result = E.Result(self.ante, called, self.hole, self.board, self.dealer)
        total = r.back + self.aa_back
        bal = await self.wager.settle(total)
        lines = [r.line() + "."]
        if called and r.outcome in ("win", "no_qualify"):
            lines.append(f"Ante +{fmt(r.ante_back - self.ante)}" + (f" · call +{fmt(r.call_back - r.call)}"
                                                                     if r.call_back > r.call else " · call returned"))
        lines.append(result_line(self.wager.stake, total, bal))
        self.summary = "\n".join(lines)

    async def show(self, interaction: discord.Interaction) -> None:
        view = AgainView(self.user, self.ante, self.aa) if self.finished else self
        file = await asyncio.to_thread(self.picture)
        await answer_edit(interaction, embed=self.embed(), attachments=[file], view=view)
        view.message = interaction.message

    async def on_timeout(self) -> None:
        async with self.lock:
            if self.finished:
                return
            await self.finish(False)
            if self.message:
                view = AgainView(self.user, self.ante, self.aa)
                try:
                    file = await asyncio.to_thread(self.picture)
                    await self.message.edit(embed=self.embed(), attachments=[file], view=view)
                    view.message = self.message
                except discord.HTTPException:
                    pass

    # ------------------------------------------------------------- buttons
    @discord.ui.button(label="Call", style=discord.ButtonStyle.success, emoji="✅")
    async def call_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with self.lock:
            if self.finished:
                return await interaction.response.defer()
            extra = self.ante * E.CALL_MULT
            if not await self.wager.add_stake(extra):
                return await interaction.response.send_message(
                    f"You need {fmt(extra)} to call. You can still fold.", ephemeral=True)
            await self.finish(True)
            await self.show(interaction)

    @discord.ui.button(label="Fold", style=discord.ButtonStyle.danger, emoji="✖️")
    async def fold_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with self.lock:
            if self.finished:
                return await interaction.response.defer()
            await self.finish(False)
            await self.show(interaction)

    @discord.ui.button(label="Advice", style=discord.ButtonStyle.secondary, emoji="💡")
    async def advice_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.finished:
            return await interaction.response.defer()
        move, why = E.advice(self.hole, self.board[:3])
        await interaction.response.send_message(f"💡 **{move.capitalize()}**: {why}.", ephemeral=True)


class AgainView(OwnedView):
    """Under a finished hand: deals a new hand (as a new message) with the same bets."""

    def __init__(self, user: discord.abc.User, ante: int, aa: int):
        super().__init__(user.id, timeout=180)
        self.ante, self.aa = ante, aa
        self.used = False
        self.lock = asyncio.Lock()
        self.again.label = f"Play again ({credits_text(ante)}" + (f" + {credits_text(aa)} AA" if aa else "") + ")"

    @discord.ui.button(label="Play again", style=discord.ButtonStyle.success, emoji="🔁")
    async def again(self, interaction: discord.Interaction, button: discord.ui.Button):
        async with self.lock:  # a double click must not start two hands
            if self.used:
                return await interaction.response.defer()
            if not await start(interaction, str(self.ante), str(self.aa) if self.aa else None):
                return
            self.used = True
            self.stop()
        try:
            await interaction.message.edit(view=None)
        except discord.HTTPException:
            pass

    async def on_timeout(self) -> None:
        if self.message and not self.used:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


async def start(interaction: discord.Interaction, ante_raw: str, aa_raw: str | None) -> bool:
    """Takes the bets and deals a hand as a reply to the interaction. False when the bets couldn't be taken (the
    player was told why)."""
    db = interaction.client.db
    aa_on, double = await side_settings(db, interaction.guild_id)
    if aa_raw and not aa_on:
        await send_error(interaction, "The AA Bonus side bet is switched off on this server.")
        return False
    wager = await take_bet(interaction, ante_raw, GAME)
    if not wager:
        return False
    ante, aa = wager.stake, 0
    if aa_raw:
        try:
            aa = parse_amount(aa_raw, await db.get_balance(interaction.guild_id, interaction.user.id))
        except BetError as e:
            await wager.refund()
            await send_error(interaction, str(e))
            return False
        aa = min(aa, ante)          # the side bet is at most the ante
        if not await wager.add_stake(aa):
            await wager.refund()
            await send_error(interaction, f"You can't afford the AA Bonus of {fmt(aa)} on top of the ante.")
            return False
    view = HoldemView(wager, interaction.user, ante, aa, double)
    file = await asyncio.to_thread(view.picture)
    await post_game(interaction, **tag(interaction.user), embed=view.embed(), file=file, view=view)
    view.message = await game_message(interaction)
    return True


class Holdem(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="holdem", description="Easy Hold'em: poker against the dealer, one choice per hand.")
    @app_commands.describe(ante="Your ante (e.g. 1000 or 2.5k). Calling costs twice this more",
                           aa_bonus="Optional side bet, at most the ante: pays 7:1 to 100:1 on a pair of aces or "
                                    "better in your cards and the flop")
    @gambling_only()
    async def holdem(self, interaction: discord.Interaction, ante: str, aa_bonus: str | None = None):
        await start(interaction, ante, aa_bonus)


async def setup(bot):
    await bot.add_cog(Holdem(bot))
