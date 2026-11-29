"""The shop catalog and per-server prices.

Most items have one price. Items sold in fixed durations (mute/deafen, timeout) have a price per duration,
stored under keys like "voice1" or "timeout15". Mute and deafen share the "voice" prices, so they always
cost the same.

Prices grow with the buyer's wealth (balance plus credits in play), so the shop stings everyone alike: each
option costs a share of it (its "share", a percent), but never less than its set price, which works as the
minimum. A price of 0 takes an option off sale; a share of 0 keeps it at the flat price (the chicken).
"""
from dataclasses import dataclass

import config
from utils.bignum import credits_text


@dataclass(frozen=True)
class Item:
    key: str
    how: str  # how to buy it, shown in /shop
    emoji: str
    name: str
    description: str
    durations: tuple[int, ...] = ()  # minutes; each one is priced separately

    def price_key(self, minutes: int | None = None) -> str:
        return self.key if minutes is None else f"{self.key}{minutes}"


def duration_label(minutes: int) -> str:
    return f"{minutes} minute{'s' if minutes != 1 else ''}"


def _delay_text() -> str:
    m, s = divmod(config.RANDOM_KICK_MAX_DELAY, 60)
    return duration_label(m) if not s else f"{config.RANDOM_KICK_MAX_DELAY} seconds"


VOICE_DURATIONS = (1, 5)
TIMEOUT_DURATIONS = (5, 15, 30)

ITEMS: dict[str, Item] = {i.key: i for i in [
    Item("chicken", "/buy chicken", "🐓", "Fighting chicken",
         "Lets you play `/cockfight`. It gets stronger with every fight it wins, and dies when it loses."),
    Item("disconnect", "/buy disconnect", "🔌", "Voice disconnect",
         "Kick someone out of the voice channel they're in."),
    Item("voice", "/buy mute · /buy deafen", "🔇", "Voice mute or deafen",
         "Server-mute someone (they can't talk) or server-deafen them (they can't hear) in voice. "
         "Buying again adds time.", durations=VOICE_DURATIONS),
    Item("timeout", "/buy timeout", "⏳", "Timeout",
         "Time someone out: no chatting, reacting or joining voice. Buying again adds time.",
         durations=TIMEOUT_DURATIONS),
    Item("nickname", "/buy nickname", "🏷️", "Nickname change",
         "Change someone's nickname on this server."),
    Item("randomkick", "/buy random-kick", "🎲", "Random kick",
         f"Disconnects a random person in voice (anyone, even you) at a random moment within "
         f"{_delay_text()}. Completely secret: nobody else can see that you bought it."),
]}

# Every separately priced option: price key -> label.
PRICE_LABELS: dict[str, str] = {}
for _item in ITEMS.values():
    if _item.durations:
        for _m in _item.durations:
            PRICE_LABELS[_item.price_key(_m)] = f"{_item.name} · {duration_label(_m)}"
    else:
        PRICE_LABELS[_item.key] = _item.name


async def get_prices(db, guild_id: int, user_id: int | None = None) -> dict[str, int]:
    """Every option's price for this player. Without a player, the set (minimum) prices."""
    floors = await get_floors(db, guild_id)
    if user_id is None:
        return floors
    shares = await get_shares(db, guild_id)
    wealth = await wealth_of(db, guild_id, user_id)
    return {key: scaled_price(floor, shares[key], wealth) for key, floor in floors.items()}


async def get_floors(db, guild_id: int) -> dict[str, int]:
    custom = await db.get_setting(guild_id, "shop_prices", {})
    return {key: int(custom.get(key, config.SHOP_PRICES[key])) for key in PRICE_LABELS}


async def get_shares(db, guild_id: int) -> dict[str, float]:
    custom = await db.get_setting(guild_id, "shop_shares", {})
    return {key: float(custom.get(key, config.SHOP_SHARES[key])) for key in PRICE_LABELS}


async def wealth_of(db, guild_id: int, user_id: int) -> int:
    """Balance plus credits in play, so putting chips on a table first doesn't make the shop cheaper."""
    balance = int(await db.get_balance(guild_id, user_id))
    return max(0, balance) + max(0, await db.escrow_of(guild_id, user_id))


def scaled_price(floor: int, share: float, wealth: int) -> int:
    if floor <= 0:
        return 0
    basis_points = round(min(max(share, 0), 100) * 100)  # exact integer math, for balances of any size
    return max(floor, wealth * basis_points // 10_000)


def share_text(share: float) -> str:
    return f"{share:g}%"


def price_text(price: int) -> str:
    return "Not for sale" if price <= 0 else f"**{credits_text(price)}** {config.COIN}"


def rule_text(floor: int, share: float) -> str:
    """How an option is priced, for admins: "13% of wealth, at least 5,000"."""
    if floor <= 0:
        return "Not for sale"
    if share <= 0:
        return price_text(floor)
    return f"**{share_text(share)}** of wealth, at least {price_text(floor)}"


def item_price_text(item: Item, prices: dict[str, int]) -> str:
    if not item.durations:
        return price_text(prices[item.key])
    return " · ".join(f"{duration_label(m)}: {price_text(prices[item.price_key(m)])}" for m in item.durations)


def item_rule_text(item: Item, floors: dict[str, int], shares: dict[str, float]) -> str:
    keys = [item.price_key(m) for m in item.durations] if item.durations else [item.key]
    parts = [rule_text(floors[k], shares[k]) for k in keys]
    if not item.durations:
        return parts[0]
    return " · ".join(f"{duration_label(m)}: {t}" for m, t in zip(item.durations, parts))
