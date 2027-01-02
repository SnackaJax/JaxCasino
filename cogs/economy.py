"""Player economy: balance, daily reward, paying others, leaderboard, stats and help."""
import math
import re

import discord
from discord import app_commands
from discord.ext import commands

import config
from utils.economy import BetError, fmt, parse_amount, send_error
from utils.restart import send_panel
from utils.bignum import SUFFIX_NAMES, SUFFIX_ONES, SUFFIX_TENS, SUFFIXES, credits_text, short
from utils.checks import is_admin
from utils.views import BaseView

# /help: a home page with the common commands, and a dropdown with every category. Each line takes its text from
# the registered command itself, so descriptions stay current. A command that isn't loaded (switched off) is left
# out, and any command not sorted into a page below shows up on "More commands", so new ones are never missing.
HELP_HOME = ["casino", "claim", "balance", "blackjack", "slots", "pay", "leaderboard", "stats", "shop", "restart"]
HELP_PAGES = {   # key: (emoji, title, short text under the title, commands)
    "economy": ("💰", "Money & stats", "Your credits, paying others and the stats pages.",
                ["balance", "claim", "restart", "pay", "leaderboard", "stats", "resetstats", "serverstats", "crux"]),
    "casino": ("🎰", "The casino (/casino)", None, ["casino"]),
    "instant": ("⚡", "Instant games", "One command, one result.",
                ["coinflip", "dice", "roulette", "wheel", "cockfight", "chicken"]),
    "buttons": ("🃏", "Card & button games", "Games you play with buttons: cash out whenever you like.",
                ["blackjack", "holdem", "higherlower", "videopoker", "mines", "crash", "tower", "slots", "paytable",
                 "bangerbash", "bangerbash-paytable"]),
    "multi": ("👥", "Multiplayer", "Play against or alongside other players.",
              ["duel", "horserace", "lottery buy", "lottery info", "poker create", "poker leave", "poker close"]),
    "shop": ("🛒", "Shop", "Spend credits on a fighting chicken or on (harmless) mischief.",
             ["shop", "buy chicken", "buy disconnect", "buy mute", "buy deafen", "buy timeout", "buy nickname",
              "buy random-kick"]),
}
# admin-only pages: every subcommand of these groups is listed, plus the extra commands
HELP_ADMIN_GROUPS = ["admin", "config"]
HELP_ADMIN_EXTRA = ["lottery draw"]


def _help_commands(tree: app_commands.CommandTree) -> dict[str, app_commands.Command]:
    """Every runnable command by its full name ("lottery buy"), from the bot's command tree."""
    out = {}

    def walk(cmd):
        if isinstance(cmd, app_commands.Group):
            for sub in cmd.commands:
                walk(sub)
        elif isinstance(cmd, app_commands.Command):
            out[cmd.qualified_name] = cmd

    for cmd in tree.get_commands():
        walk(cmd)
    return out


def suffix_help() -> str:
    """The "Big numbers" page of /help: the suffixes with their names and numbers of zeros. Past Vg only every tenth,
    and how the ones in between are made: all 101 would hardly fit in an embed (4,096 characters)."""
    tens = {s for s, _ in SUFFIX_TENS}
    rows = "\n".join(f"{s:<7}{SUFFIX_NAMES[s]:<19}{zeros:>5}" for s, zeros in SUFFIXES if zeros <= 63 or s in tens)
    ones = ", ".join(f"{s} {3 * i}" for i, (s, _) in enumerate(SUFFIX_ONES, 1))
    last, zeros = SUFFIXES[-1]
    return ("Very large amounts are shortened to a number and a suffix: **453Ud** is 453 undecillion, "
            "a 453 with 36 zeros behind it. Each suffix is 1,000 times the one before it.\n"
            f"```\n{'Suffix':<7}{'Name':<19}{'Zeros':>5}\n{rows}\n```\n"
            "From Vg on, the nine suffixes between two rows put a letter or two in front, which adds zeros: "
            f"{ones}. So **Uvg** (unvigintillion) has 63 + 3 = 66 zeros, and **Qatg** has 93 + 12 = 105.\n"
            "You can type them wherever you enter an amount, in capitals or not: `2.5k`, `10qa`, `1.2ud`.\n"
            f"From 1,000{last} on, amounts look like `1.23e{zeros + 3}`: "
            f"1.23 with the decimal point moved {zeros + 3} places to the right.")


RANKS = ["🥇", "🥈", "🥉", "4️⃣", "5️⃣", "6️⃣", "7️⃣", "8️⃣", "9️⃣", "🔟"]


LEADERBOARD_WIDTH = 300    # characters of a balance in full: ten that long still fit in an embed (4,096)


def leaderboard_lines(rows) -> list[str]:
    """Two lines per player: rank and name, and below that their balance in full and short ("9,234,324 - 9.23 M").
    Always every digit, so players can count their zeroes; only a balance of over 225 digits is just shown short."""
    out = []
    for i, r in enumerate(rows):
        full, brief = f"{r['balance']:,}", short(r["balance"])      # not credits_text: that shortens from 31 digits
        text = re.sub(r"(?<=\d)([A-Za-z]+)$", r" \1", brief)   # 256Qi -> 256 Qi (1.23e36 stays as it is)
        if full != brief and len(full) <= LEADERBOARD_WIDTH:     # below 1,000 both are the same
            text = f"{full} - {text}"
        out.append(f"{RANKS[i]} <@{r['user_id']}>\n{text}")
    return out


class HelpView(BaseView):
    """The /help message: a dropdown that switches between the pages (only the player who asked sees it)."""

    def __init__(self, bot, interaction: discord.Interaction, admin: bool):
        super().__init__(timeout=14 * 60)   # an ephemeral reply can be edited for 15 minutes
        self.bot = bot
        self.interaction = interaction
        self.cmds = _help_commands(bot.tree)
        self.ids = getattr(bot, "command_ids", {})
        self.pages = {k: v for k, v in HELP_PAGES.items() if any(c in self.cmds for c in v[3])}
        listed = set(HELP_HOME).union(*(v[3] for v in HELP_PAGES.values()), HELP_ADMIN_EXTRA, {"help"})
        self.other = sorted(n for n in self.cmds
                            if n not in listed and n.split(" ")[0] not in HELP_ADMIN_GROUPS)
        self.admin = admin
        options = [discord.SelectOption(label="Common commands", value="home", emoji="⭐", default=True)]
        options += [discord.SelectOption(label=title, value=key, emoji=emoji)
                    for key, (emoji, title, _, _) in self.pages.items()]
        options.append(discord.SelectOption(label="Big numbers", value="numbers", emoji="🔢"))
        if self.other:
            options.append(discord.SelectOption(label="More commands", value="other", emoji="🧩"))
        if admin:
            options.append(discord.SelectOption(label="Admin", value="admin", emoji="🛡️"))
        self.menu = discord.ui.Select(placeholder="Pick a category", options=options)
        self.menu.callback = self.picked
        self.add_item(self.menu)

    def line(self, name: str) -> str | None:
        cmd = self.cmds.get(name)
        if cmd is None:
            return None
        root = name.split(" ")[0]
        link = f"</{name}:{self.ids[root]}>" if root in self.ids else f"`/{name}`"
        return f"{link} — {cmd.description}"

    def lines(self, names) -> str:
        return "\n".join(filter(None, (self.line(n) for n in names)))

    def page(self, key: str) -> discord.Embed:
        embed = discord.Embed(color=discord.Color.purple())
        embed.set_footer(text="Pick a category in the menu below · Click a command to use it")
        if key == "home":
            embed.title = "🎰 JaxCasino — common commands"
            embed.description = (
                f"New players start with {fmt(config.STARTING_BALANCE)}. "
                f"Minimum bet is {fmt(config.MIN_BET)}. Bet any whole amount (like `1234`), "
                f"or use a shortcut: `2.5k`, `1m`, `half`, `quarter`, `1/3`, `all`. "
                f"What `Qa`, `Dc` and `Ud` mean is under **Big numbers** in the menu.\n"
                f"Broke? `/restart` gives you {fmt(config.RESTART_AMOUNT)}.\n\n" + self.lines(HELP_HOME))
        elif key == "numbers":
            embed.title = "🔢 Big numbers"
            embed.description = suffix_help()
        elif key == "other":
            embed.title = "🧩 More commands"
            embed.description = self.lines(self.other)
        elif key == "admin":
            embed.title = "🛡️ Admin"
            names = [n for n in self.cmds if n.split(" ")[0] in HELP_ADMIN_GROUPS] + HELP_ADMIN_EXTRA
            embed.description = "Only admins can use these.\n\n" + self.lines(names)
        else:
            emoji, title, text, names = self.pages[key]
            if key == "casino":
                from cogs.spinfrenzy import GAMES
                text = ("The casino inside Discord. Join a voice channel and open it with `/casino`, or pick a "
                        "game to jump straight in. Games: " + ", ".join(GAMES.values()) + ".")
            embed.title = f"{emoji} {title}"
            embed.description = (f"{text}\n\n" if text else "") + self.lines(names)
        if len(embed.description) > 4096:
            embed.description = embed.description[:4093] + "…"
        return embed

    async def picked(self, interaction: discord.Interaction) -> None:
        key = self.menu.values[0]
        for option in self.menu.options:
            option.default = option.value == key
        await interaction.response.edit_message(embed=self.page(key), view=self)

    async def on_timeout(self):
        try:
            await self.interaction.edit_original_response(view=None)
        except discord.HTTPException:
            pass


class Economy(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Check your (or someone else's) balance.")
    async def balance(self, interaction: discord.Interaction, user: discord.Member | None = None):
        user = user or interaction.user
        if user.bot:   # looking one up would open an account for it with the starting balance
            await send_error(interaction, "Bots don't have a balance.")
            return
        bal = await self.bot.db.get_balance(interaction.guild_id, user.id)
        embed = discord.Embed(description=f"{user.mention} has {fmt(bal)}", color=discord.Color.gold())
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="claim", description=f"Claim your {credits_text(config.DAILY_AMOUNT)} credits (once every 24 hours).")
    async def claim(self, interaction: discord.Interaction):
        ok, next_at, bal = await self.bot.db.claim_daily(interaction.guild_id, interaction.user.id)
        if not ok:
            await send_error(interaction, f"You already claimed today. Come back <t:{int(next_at)}:R>.")
            return
        embed = discord.Embed(
            title="🎁 Daily reward",
            description=f"You received {fmt(config.DAILY_AMOUNT)}!\nBalance: {fmt(bal)}",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="restart",
                          description=f"Broke? Press a button to get {credits_text(config.RESTART_AMOUNT)} credits.")
    async def restart(self, interaction: discord.Interaction):
        await send_panel(interaction)

    @app_commands.command(name="pay", description="Send credits to another player.")
    @app_commands.describe(user="Who to pay", amount="Any amount (e.g. 1234) or a shortcut: 2.5k, 1m, half, 1/4, all")
    async def pay(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        if user.bot or user.id == interaction.user.id:
            await send_error(interaction, "You can't pay yourself or a bot.")
            return
        db = self.bot.db
        bal = await db.get_balance(interaction.guild_id, interaction.user.id)
        try:
            value = parse_amount(amount, bal)
        except BetError as e:
            await send_error(interaction, str(e))
            return
        status, again = "poor", 0
        if value > 0:
            status, again = await db.transfer(interaction.guild_id, interaction.user.id, user.id, value)
        if status == "wait":
            await send_error(interaction, f"You already paid {user.mention} recently. You can pay them again "
                                          f"<t:{math.ceil(again)}:R>.")
            return
        if status != "ok":
            await send_error(interaction, f"You can't afford that. Your balance is {fmt(bal)}.")
            return
        embed = discord.Embed(
            description=f"💸 {interaction.user.mention} paid {fmt(value)} to {user.mention}.",
            color=discord.Color.green(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="leaderboard", description="The richest players on this server.")
    async def leaderboard(self, interaction: discord.Interaction):
        rows = await self.bot.db.leaderboard(interaction.guild_id, 10)
        embed = discord.Embed(
            title="🏆 Leaderboard",
            description="\n".join(leaderboard_lines(rows)) or "Nobody has played yet.",
            color=discord.Color.gold(),
        )
        await interaction.response.send_message(embed=embed)

    # /stats lives in cogs/playerstats.py (balance graph and stats per period).

    @app_commands.command(name="help", description="All games and commands, by category.")
    async def help(self, interaction: discord.Interaction):
        view = HelpView(self.bot, interaction, await is_admin(self.bot, interaction.user, interaction.guild))
        await interaction.response.send_message(embed=view.page("home"), view=view, ephemeral=True)

async def setup(bot):
    await bot.add_cog(Economy(bot))
