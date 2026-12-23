"""Permission and channel checks for slash commands."""
import discord
from discord import app_commands

import config


class NotAdmin(app_commands.CheckFailure):
    pass


class WrongChannel(app_commands.CheckFailure):
    def __init__(self, channels: set[int]):
        super().__init__()
        self.channels = channels


async def is_admin(bot, user: discord.abc.User, guild: discord.Guild | None) -> bool:
    if guild is None:
        return False
    if user.id == guild.owner_id or user.id in config.ADMIN_USER_IDS:
        return True
    if user.id in await bot.db.get_setting(guild.id, "admin_users", []):
        return True
    roles = config.ADMIN_ROLE_IDS | set(await bot.db.get_setting(guild.id, "admin_roles", []))
    member = user if isinstance(user, discord.Member) else guild.get_member(user.id)
    return bool(member and any(r.id in roles for r in member.roles))


async def in_gambling_channel(interaction: discord.Interaction) -> bool:
    """Whether this is a configured gambling channel, or a thread inside one."""
    ch = interaction.channel
    return bool({ch.id, getattr(ch, "parent_id", None)}
                & await gambling_channels(interaction.client, interaction.guild_id))


def is_chat_game(command) -> bool:
    """Whether a slash command plays a game in the channel: the ones marked with gambling_only()."""
    return any(getattr(check, "chat_game", False) for check in getattr(command, "checks", ()))


async def gambling_channels(bot, guild_id: int) -> set[int]:
    return config.GAMBLING_CHANNEL_IDS | set(await bot.db.get_setting(guild_id, "gambling_channels", []))


def admin_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if await is_admin(interaction.client, interaction.user, interaction.guild):
            return True
        raise NotAdmin()

    predicate.admin_only = True
    return app_commands.check(predicate)


def is_admin_command(command) -> bool:
    """Whether only admins can use this command (it carries the admin_only check)."""
    return any(getattr(check, "admin_only", False) for check in getattr(command, "checks", ()))


def gambling_only():
    """Only allows the command in a configured gambling channel (or a thread inside one)."""

    async def predicate(interaction: discord.Interaction) -> bool:
        if await in_gambling_channel(interaction):
            return True
        raise WrongChannel(await gambling_channels(interaction.client, interaction.guild_id))

    predicate.chat_game = True
    return app_commands.check(predicate)
