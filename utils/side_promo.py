"""The side bet promotion: a multiplier per server on side bet wins, set on the admin panel's Game settings page.

It covers blackjack's Perfect Pairs and 21+3 in the Activity (activity/blackjack.py, and the autoplay API); other
games can use it for their own side bets with a setting of their own. A win is paid out as usual (stake and winnings) and
that whole amount is then multiplied, rounded down to a whole credit: at 1.5×, 100 on a mixed pair (6:1) returns
1,050 instead of 700. The payback grows by the same factor (Perfect Pairs 94% -> 141% at 1.5×), so anything past
about 1.05× costs the house.

Saved in the settings table as a percentage (100 is off). Before this was a multiplier it was an on/off switch
(LEGACY): a server that never picked a multiplier still gets 2× while that old switch is on.
"""
from __future__ import annotations

CHOICES = (100, 110, 125, 150, 200)     # percent; 100 = off
OFF = 100
BJ_SETTING = "bj_side_mult"
LEGACY = {BJ_SETTING: "bj_double_side"}     # setting -> the on/off switch it replaced


def clean(value) -> int:
    """A saved value as one of CHOICES: the old switch's true is 2×, anything unknown is off."""
    if value is True:
        return 200
    if type(value) is int and value in CHOICES:
        return value
    return OFF


async def read(db, guild_id: int, key: str) -> int:
    """The server's multiplier (BJ_SETTING, or another game's setting), in percent."""
    value = await db.get_setting(guild_id, key)
    if value is None and key in LEGACY:
        value = await db.get_setting(guild_id, LEGACY[key], False)
    return clean(value)


def apply(amount: int, pct: int) -> int:
    """A side bet's payout (stake and winnings) with the multiplier on it."""
    return amount * pct // 100


def label(pct: int) -> str:
    """1.1×, 1.25×, 1.5×, 2×"""
    return f"{pct / 100:g}×"
