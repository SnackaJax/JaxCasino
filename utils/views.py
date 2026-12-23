"""Reusable Discord UI views.

Every view and modal in the bot derives from BaseView / BaseModal so that a crash inside a button
handler is logged with context and the player is told something went wrong, instead of the
button silently doing nothing.
"""
import functools
import logging

import aiohttp
import discord

from utils.economy import UNPOSTED, refund_unposted, tag

log = logging.getLogger("jaxcasino.ui")

# What a call to Discord fails with: a refusal, a broken connection or a timeout (TimeoutError is an OSError).
CONNECTION_ERRORS = (discord.HTTPException, aiohttp.ClientError, OSError)


def describe(interaction: discord.Interaction) -> str:
    user = interaction.user
    return f"{user} ({user.id})" if user else "unknown user"


async def tell_user_it_failed(interaction: discord.Interaction) -> None:
    msg = "❌ Something went wrong with that button. The error was logged; please tell an admin."
    try:
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)
    except discord.HTTPException:
        pass


# ---------------------------------------------------------------- answering a command or button that came in too late
# Discord drops a command or button press that isn't answered within 3 seconds ("Unknown interaction"). A bet has been
# taken by then, so a chat game goes on without the interaction: through a normal message in the channel.
TOO_LATE = 10062
LATE_MESSAGE = "late_message"   # on interaction.extras: the message that stands in for the interaction's answer


async def post_game(interaction: discord.Interaction, **kwargs) -> None:
    """interaction.response.send_message for a game's message, or a normal message when it's too late to answer."""
    try:
        await interaction.response.send_message(**kwargs)
        return
    except discord.NotFound as e:
        if e.code != TOO_LATE or interaction.channel is None:
            raise
    _rewind(kwargs)
    interaction.extras[LATE_MESSAGE] = await interaction.channel.send(**kwargs)
    interaction.extras.pop(UNPOSTED, None)   # the game is on screen: its bet must not be refunded any more
    log.warning("Too late to answer %s; posted the game as a normal message", describe(interaction))


async def game_message(interaction: discord.Interaction) -> discord.Message | discord.InteractionMessage:
    """The message post_game posted."""
    return interaction.extras.get(LATE_MESSAGE) or await interaction.original_response()


async def answer_edit(interaction: discord.Interaction, **kwargs) -> None:
    """interaction.response.edit_message for a game's button, or a direct edit when it's too late to answer."""
    try:
        await interaction.response.edit_message(**kwargs)
        return
    except discord.NotFound as e:
        if e.code != TOO_LATE or interaction.message is None:
            raise
    _rewind(kwargs)
    await interaction.message.edit(**kwargs)
    interaction.extras[LATE_MESSAGE] = interaction.message
    interaction.extras.pop(UNPOSTED, None)
    log.warning("Too late to answer %s; edited the game's message directly", describe(interaction))


async def edit_game(interaction: discord.Interaction, **kwargs) -> None:
    """interaction.edit_original_response for a game's later updates, wherever its message was posted."""
    late = interaction.extras.get(LATE_MESSAGE)
    if late is not None:
        await late.edit(**kwargs)
    else:
        await interaction.edit_original_response(**kwargs)


async def try_edit(interaction: discord.Interaction, **kwargs) -> bool:
    """edit_game for a frame that may be missed: False when Discord doesn't take it (or the message is gone)."""
    try:
        await edit_game(interaction, **kwargs)
        return True
    except CONNECTION_ERRORS as e:
        log.info("Skipped a frame of %s: %r", describe(interaction), e)
        return False


async def show_result(interaction: discord.Interaction, **kwargs) -> None:
    """The result of a game that is settled already: on its message, or in a new one when that can't be changed."""
    if not await try_edit(interaction, **kwargs) and interaction.channel is not None:
        _rewind(kwargs)
        try:
            await interaction.channel.send(**tag(interaction.user), **kwargs)
        except CONNECTION_ERRORS as e:
            log.warning("Couldn't show the result of %s: %r", describe(interaction), e)


def _rewind(kwargs: dict) -> None:
    """The failed try has read the pictures already."""
    for f in (kwargs.get("file"), *(kwargs.get("attachments") or ())):
        if isinstance(f, discord.File):
            f.reset()


class BaseView(discord.ui.View):
    """A view that logs errors from button callbacks and timeouts."""

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # on_timeout runs in a background task, so an exception there would otherwise vanish.
        if "on_timeout" in cls.__dict__:
            original = cls.__dict__["on_timeout"]

            @functools.wraps(original)
            async def on_timeout(self):
                log.debug("%s timed out", type(self).__name__)
                try:
                    await original(self)
                except Exception:
                    log.exception("Error in %s.on_timeout", type(self).__name__)

            cls.on_timeout = on_timeout

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        label = getattr(item, "label", None) or getattr(item, "custom_id", None) or type(item).__name__
        log.error("Error in %s, button %r, pressed by %s", type(self).__name__, label, describe(interaction),
                  exc_info=error)
        await refund_unposted(interaction)
        await tell_user_it_failed(interaction)


class BaseModal(discord.ui.Modal):
    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        log.error("Error in %s, submitted by %s", type(self).__name__, describe(interaction), exc_info=error)
        await refund_unposted(interaction)
        await tell_user_it_failed(interaction)


class OwnedView(BaseView):
    """A view whose buttons only the owner may press."""

    def __init__(self, owner_id: int, timeout: float | None = 120):
        super().__init__(timeout=timeout)
        self.owner_id = owner_id
        self.message: discord.Message | discord.InteractionMessage | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("This isn't your game!", ephemeral=True)
            return False
        return True

    def disable_all(self) -> None:
        for item in self.children:
            if hasattr(item, "disabled"):
                item.disabled = True


class ConfirmView(OwnedView):
    def __init__(self, owner_id: int, timeout: float = 30):
        super().__init__(owner_id, timeout=timeout)
        self.value: bool | None = None

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.danger, emoji="✔️")
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = True
        self.disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary, emoji="✖️")
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.value = False
        self.disable_all()
        await interaction.response.edit_message(view=self)
        self.stop()
