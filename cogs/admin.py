"""Admin credit management and bot configuration."""
import logging
import time

import discord
from discord import app_commands
from discord.ext import commands

import config
from activity.weblogin import WEB_SETTING
from cogs.serverstats import MIN_PLAYS_FOR_ODDS, ODDS_GAMES, game_name
from utils.checks import admin_only, gambling_channels
from utils.bignum import credits_text, parse_short
from utils.economy import fmt, send_error
from utils.shop import ITEMS, PRICE_LABELS, get_floors, get_shares, item_rule_text, rule_text
from utils.views import ConfirmView

MAX_AMOUNT = 10**15   # shop prices (an integer option: Discord caps those at 2^53)
AMOUNT_HELP = "Credits: 5000, 2.5m, 1.2b, 3.4t, 5qa ... (any size)"


async def read_amount(interaction: discord.Interaction, raw: str, minimum: int = 1) -> int | None:
    """An amount typed into an /admin command (any size, shortcuts allowed); sends an error and returns None if
    it isn't one."""
    n = parse_short(raw)
    if n is None or n < minimum:
        shown = raw if len(raw) <= 50 else raw[:50] + "…"
        await send_error(interaction, f"`{shown}` isn't an amount of credits"
                                      f"{' of 1 or more' if minimum else ''}. Use a whole number like `5000`, "
                                      f"or a shortcut: `2.5m`, `1.2b`, `3.4t`.")
        return None
    return n

log = logging.getLogger("jaxcasino.admin")


def admin_embed(text: str, color=discord.Color.blurple()) -> discord.Embed:
    return discord.Embed(description=text, color=color)


def mentions(kind: str, ids, limit: int = 30) -> str:
    """A list of <#channel>, <@user> or <@&role> mentions that fits in one embed field."""
    ids = sorted(ids)
    more = f" and {len(ids) - limit} more" if len(ids) > limit else ""
    return ", ".join(f"<{kind}{i}>" for i in ids[:limit]) + more


class Admin(commands.Cog):
    admin = app_commands.Group(name="admin", description="Manage player credits (admins only).")
    cfg = app_commands.Group(name="config", description="Configure the bot (admins only).")

    def __init__(self, bot):
        self.bot = bot

    # ------------------------------------------------------------ credits
    @staticmethod
    async def refuse_bot(interaction: discord.Interaction, user: discord.Member) -> bool:
        """Bots (this one included) aren't players: credits given to one would just be gone from the game."""
        if user.bot:
            await send_error(interaction, "Bots can't have credits. Pick a player.")
            return True
        return False

    @admin.command(name="give", description="Give credits to a player.")
    @admin_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def give(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        if await self.refuse_bot(interaction, user) or (amount := await read_amount(interaction, amount)) is None:
            return
        bal = await self.bot.db.add_balance(interaction.guild_id, user.id, amount)
        await interaction.response.send_message(embed=admin_embed(
            f"➕ Gave {fmt(amount)} to {user.mention}. New balance: {fmt(bal)}", discord.Color.green()))

    @admin.command(name="remove", description="Remove credits from a player (balance won't go below 0).")
    @admin_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def remove(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        if await self.refuse_bot(interaction, user) or (amount := await read_amount(interaction, amount)) is None:
            return
        bal = await self.bot.db.add_balance(interaction.guild_id, user.id, -amount)
        await interaction.response.send_message(embed=admin_embed(
            f"➖ Removed {fmt(amount)} from {user.mention}. New balance: {fmt(bal)}", discord.Color.orange()))

    @admin.command(name="set", description="Set a player's balance to an exact amount.")
    @admin_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def set_(self, interaction: discord.Interaction, user: discord.Member, amount: str):
        if await self.refuse_bot(interaction, user) or (amount := await read_amount(interaction, amount, 0)) is None:
            return
        await self.bot.db.set_balance(interaction.guild_id, user.id, amount)
        await interaction.response.send_message(embed=admin_embed(
            f"✏️ Set {user.mention}'s balance to {fmt(amount)}."))

    @admin.command(name="uncrux", description="End a player's crux (their break from the casino) early.")
    @admin_only()
    async def uncrux(self, interaction: discord.Interaction, user: discord.Member):
        until = await self.bot.db.crux_until(interaction.guild_id, user.id)
        if not until:
            await interaction.response.send_message(embed=admin_embed(f"{user.mention} doesn't have a crux."),
                                                    ephemeral=True)
            return
        await self.bot.db.remove_crux(interaction.guild_id, user.id)
        log.info("Crux of %s in guild %s ended early by %s", user.id, interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=admin_embed(
            f"🧊 Ended {user.mention}'s crux (it would have run until <t:{int(until)}:f>). They can play again.",
            discord.Color.green()))

    async def _everyone(self, guild: discord.Guild) -> list[int]:
        if not guild.chunked:
            await guild.chunk()
        return [m.id for m in guild.members if not m.bot]

    async def _bulk(self, interaction: discord.Interaction, amount: int, give: bool):
        members = await self._everyone(interaction.guild)
        verb = "give" if give else "remove"
        prep = "to" if give else "from"
        view = ConfirmView(interaction.user.id)
        await interaction.response.send_message(
            embed=admin_embed(
                f"⚠️ Are you sure you want to **{verb} {fmt(amount)} {prep} all {credits_text(len(members))} members**?"
                + ("" if give else "\nBalances will not go below 0."),
                discord.Color.orange(),
            ),
            view=view,
            ephemeral=True,
        )
        await view.wait()
        if not view.value:
            msg = "Cancelled." if view.value is False else "Timed out — nothing was changed."
            await interaction.edit_original_response(embed=admin_embed(f"✖️ {msg}"), view=None)
            return
        await self.bot.db.bulk_add(interaction.guild_id, members, amount if give else -amount)
        await interaction.edit_original_response(embed=admin_embed("✅ Done."), view=None)
        text = (f"📢 {interaction.user.mention} gave {fmt(amount)} to **everyone**!" if give
                else f"📢 {interaction.user.mention} removed {fmt(amount)} from **everyone**.")
        await interaction.followup.send(embed=admin_embed(
            text, discord.Color.green() if give else discord.Color.red()))

    @admin.command(name="give-all", description="Give credits to every member (asks for confirmation).")
    @admin_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def give_all(self, interaction: discord.Interaction, amount: str):
        if (amount := await read_amount(interaction, amount)) is not None:
            await self._bulk(interaction, amount, give=True)

    @admin.command(name="remove-all", description="Remove credits from every member (asks for confirmation).")
    @admin_only()
    @app_commands.describe(amount=AMOUNT_HELP)
    async def remove_all(self, interaction: discord.Interaction, amount: str):
        if (amount := await read_amount(interaction, amount)) is not None:
            await self._bulk(interaction, amount, give=False)

    # ------------------------------------------------------------- config
    async def _toggle(self, interaction: discord.Interaction, key: str, value: int, add: bool,
                      label: str) -> None:
        await self.bot.db.update_setting(
            interaction.guild_id, key, lambda now: sorted({*now, value} if add else {*now} - {value}), [])
        text = f"✅ {label} {'added' if add else 'removed'}."
        fixed = {"gambling_channels": config.GAMBLING_CHANNEL_IDS, "admin_roles": config.ADMIN_ROLE_IDS,
                 "admin_users": config.ADMIN_USER_IDS}[key]
        if not add and value in fixed:
            text = f"⚠️ {label} is set in the bot's .env file, so it stays active until it's removed there."
        await interaction.response.send_message(embed=admin_embed(text), ephemeral=True)

    @cfg.command(name="channel-add", description="Allow games in a channel.")
    @admin_only()
    async def channel_add(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await self._toggle(interaction, "gambling_channels", channel.id, True, f"Gambling channel {channel.mention}")

    @cfg.command(name="channel-remove", description="Stop allowing games in a channel.")
    @admin_only()
    async def channel_remove(self, interaction: discord.Interaction, channel: discord.TextChannel):
        await self._toggle(interaction, "gambling_channels", channel.id, False, f"Gambling channel {channel.mention}")

    @cfg.command(name="adminrole-add", description="Give a role access to admin commands.")
    @admin_only()
    async def role_add(self, interaction: discord.Interaction, role: discord.Role):
        await self._toggle(interaction, "admin_roles", role.id, True, f"Admin role {role.mention}")

    @cfg.command(name="adminrole-remove", description="Remove a role's access to admin commands.")
    @admin_only()
    async def role_remove(self, interaction: discord.Interaction, role: discord.Role):
        await self._toggle(interaction, "admin_roles", role.id, False, f"Admin role {role.mention}")

    @cfg.command(name="adminuser-add", description="Give a user access to admin commands.")
    @admin_only()
    async def user_add(self, interaction: discord.Interaction, user: discord.Member):
        await self._toggle(interaction, "admin_users", user.id, True, f"Admin user {user.mention}")

    @cfg.command(name="adminuser-remove", description="Remove a user's access to admin commands.")
    @admin_only()
    async def user_remove(self, interaction: discord.Interaction, user: discord.User):   # may have left the server
        await self._toggle(interaction, "admin_users", user.id, False, f"Admin user {user.mention}")

    @cfg.command(name="shop-price", description="Set the minimum price of a shop item (0 takes it off sale).")
    @app_commands.describe(item="The shop item (mute and deafen share one price per duration)",
                           price="Minimum price in credits, whatever the buyer's wealth; 0 = not for sale")
    @app_commands.choices(item=[app_commands.Choice(name=label, value=key) for key, label in PRICE_LABELS.items()])
    @admin_only()
    async def shop_price(self, interaction: discord.Interaction, item: app_commands.Choice[str],
                         price: app_commands.Range[int, 0, MAX_AMOUNT]):
        await self.bot.db.update_setting(interaction.guild_id, "shop_prices", lambda now: {**now, item.value: price}, {})
        await self._shop_rule_sent(interaction, item)

    @cfg.command(name="shop-share", description="Set how much of the buyer's wealth a shop item costs.")
    @app_commands.describe(item="The shop item (mute and deafen share one price per duration)",
                           percent="Percent of the buyer's balance plus credits in play; 0 = always the minimum price")
    @app_commands.choices(item=[app_commands.Choice(name=label, value=key) for key, label in PRICE_LABELS.items()])
    @admin_only()
    async def shop_share(self, interaction: discord.Interaction, item: app_commands.Choice[str],
                         percent: app_commands.Range[float, 0, 100]):
        await self.bot.db.update_setting(interaction.guild_id, "shop_shares",
                                         lambda now: {**now, item.value: round(percent, 2)}, {})
        await self._shop_rule_sent(interaction, item)

    async def _shop_rule_sent(self, interaction: discord.Interaction, item: app_commands.Choice[str]) -> None:
        floor = (await get_floors(self.bot.db, interaction.guild_id))[item.value]
        share = (await get_shares(self.bot.db, interaction.guild_id))[item.value]
        await interaction.response.send_message(embed=admin_embed(
            f"✅ **{item.name}**: {rule_text(floor, share)}"), ephemeral=True)

    @cfg.command(name="odds-reset", description="A game's odds changed: stats highlights count only its plays from now on.")
    @app_commands.describe(game="The game whose odds or drop rates changed")
    @app_commands.choices(game=[app_commands.Choice(name=game_name(g), value=g) for g in ODDS_GAMES])
    @admin_only()
    async def odds_reset(self, interaction: discord.Interaction, game: app_commands.Choice[str]):
        now = time.time()
        await self.bot.db.update_setting(interaction.guild_id, "odds_reset", lambda was: {**was, game.value: now}, {})
        await interaction.response.send_message(embed=admin_embed(
            f"✅ **{game.name}**: odds marked as changed <t:{int(now)}:R>. In `/serverstats`, \"Best game for the "
            f"house/players\" now counts only its plays from here on (it needs {MIN_PLAYS_FOR_ODDS} plays to be "
            f"named again). Totals and charts keep the full history."), ephemeral=True)

    @cfg.command(name="website", description="Let members play the casino on the website too, logged in with Discord.")
    @app_commands.describe(enabled="On: members can log in on the website and play with their credits here")
    @admin_only()
    async def website(self, interaction: discord.Interaction, enabled: bool):
        await self.bot.db.set_setting(interaction.guild_id, WEB_SETTING, enabled)
        url = config.WEB_LOGIN_URL
        if not enabled:
            text = "✅ Website play is **off**. Members can only play inside Discord."
            server = getattr(self.bot.get_cog("SpinFrenzy"), "server", None)
            if server is not None:
                await server.close_games("Website play was just switched off in this server. Play inside Discord with /casino.",
                                         interaction.guild_id, web_only=True)
        elif url:
            text = (f"✅ Website play is **on**. Members can log in with Discord at <{url}> and play with their "
                    f"credits from this server. Only members of this server get in.")
        else:
            text = ("✅ Website play is **on** for this server, but the bot owner hasn't set up the website yet "
                    "(WEB_LOGIN_URL), so there's nowhere to log in for now.")
        log.info("Website play %s in guild %s by %s", "on" if enabled else "off", interaction.guild_id,
                 interaction.user.id)
        await interaction.response.send_message(embed=admin_embed(text), ephemeral=True)

    @cfg.command(name="show", description="Show the current bot configuration.")
    @admin_only()
    async def show(self, interaction: discord.Interaction):
        db, gid = self.bot.db, interaction.guild_id
        channels = await gambling_channels(self.bot, gid)
        roles = config.ADMIN_ROLE_IDS | set(await db.get_setting(gid, "admin_roles", []))
        users = config.ADMIN_USER_IDS | set(await db.get_setting(gid, "admin_users", []))
        embed = discord.Embed(title="⚙️ Configuration", color=discord.Color.blurple())
        embed.add_field(name="Gambling channels",
                        value=mentions("#", channels) or "None — games are disabled", inline=False)
        embed.add_field(name="Admin roles", value=mentions("@&", roles) or "None", inline=False)
        embed.add_field(name="Admin users",
                        value=mentions("@", users) or "None (server owner is always admin)",
                        inline=False)
        embed.add_field(name="Economy", value=(
            f"Starting balance: {fmt(config.STARTING_BALANCE)}\n"
            f"Daily: {fmt(config.DAILY_AMOUNT)}\n"
            f"Min bet: {fmt(config.MIN_BET)}\n"
            f"Max bet: {fmt(config.MAX_BET) if config.MAX_BET else 'unlimited'}\n"
            f"House edge: {config.HOUSE_EDGE * 100:g}% · Poker rake: {config.POKER_RAKE * 100:g}%"
        ), inline=False)
        floors, shares = await get_floors(db, gid), await get_shares(db, gid)
        embed.add_field(name="Shop prices (wealth = balance + credits in play)", value="\n".join(
            f"{i.emoji} {i.name}: {item_rule_text(i, floors, shares)}" for i in ITEMS.values()), inline=False)
        web_on = await db.get_setting(gid, WEB_SETTING, False)
        embed.add_field(name="Website play", value=(
            f"On: <{config.WEB_LOGIN_URL}>" if web_on and config.WEB_LOGIN_URL else
            "On (the website isn't set up yet)" if web_on else "Off (turn on with /config website)"), inline=False)
        resets = await db.get_setting(gid, "odds_reset", {})
        if resets:
            embed.add_field(name="Odds reset (stats highlights count plays since)", value="\n".join(
                f"{game_name(g)}: <t:{int(ts)}:f>" for g, ts in sorted(resets.items(), key=lambda kv: kv[1])),
                inline=False)
        embed.set_footer(text="Values from .env can only be changed in the .env file.")
        await interaction.response.send_message(embed=embed, ephemeral=True)


async def setup(bot):
    await bot.add_cog(Admin(bot))
