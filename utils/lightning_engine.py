"""Lightning roulette: European roulette where, after betting closes, 1-5 numbers are struck with a multiplier.

Used by activity/lightning_roulette.py. The table, spots and called bets are utils/roulette_engine.py's; only
straight-up bets pay differently:
  a straight up on a struck number   pays its multiplier, stake included (50x is 49:1 net, 500x is 499:1)
  any other straight-up win          29:1 (instead of 35:1: that difference pays for the multipliers)
  every other bet                    the usual roulette payout (a split on a struck number is not multiplied)

The odds are ours (the live-casino original doesn't publish its own). They're set so that every bet, straight ups
included, returns exactly 36/37 = 97.30%, the same as plain roulette:
  on average 2.22 numbers are struck, so a given number is struck 2.22/37 of the time, and the average multiplier
  is 130x: 37 x return = 30 + (2.22/37) x (130 - 30) = 36.
python -m utils.lightning_engine checks this exactly and prints how often things happen.
"""
from __future__ import annotations

from utils import roulette_engine as E
from utils.rng import rng

STRAIGHT_PAYS = 29                       # a straight up on a number that wasn't struck
# how many numbers are struck in a round: count -> weight (out of 100)
COUNT_WEIGHTS = {1: 35, 2: 31, 3: 18, 4: 9, 5: 7}
# each struck number's multiplier (stake included): multiplier -> weight (out of 1000)
MULT_WEIGHTS = {50: 310, 100: 440, 200: 130, 300: 60, 400: 35, 500: 25}
MAX_MULT = max(MULT_WEIGHTS)


def _weighted(weights: dict[int, int]) -> int:
    r = rng.randrange(sum(weights.values()))
    for value, w in weights.items():
        r -= w
        if r < 0:
            return value
    raise AssertionError("unreachable")


def strike() -> dict[int, int]:
    """The round's struck numbers and their multipliers (the bot's secure RNG): {number: multiplier}."""
    numbers = rng.sample(range(E.POCKETS), _weighted(COUNT_WEIGHTS))
    return {n: _weighted(MULT_WEIGHTS) for n in numbers}


def straight_number(key: str) -> int | None:
    """The number of a straight-up spot key (n0..n36), else None."""
    return int(key[1:]) if key.startswith("n") and key[1:].isdigit() else None


def pays(key: str) -> int:
    """What a spot pays per 1 staked when its number isn't struck."""
    return STRAIGHT_PAYS if straight_number(key) is not None else E.SPOTS[key].pays


def payout(key: str, stake: int, result: int, strikes: dict[int, int], la_partage: bool = False) -> int:
    """What a bet returns (stake included)."""
    n = straight_number(key)
    if n is None:
        return E.payout(key, stake, result, la_partage)
    if n != result:
        return 0
    return stake * strikes.get(n, STRAIGHT_PAYS + 1)


def _check() -> None:
    """python -m utils.lightning_engine: every spot returns exactly 36/37, plus how often things happen."""
    from fractions import Fraction as F
    n_w, m_w = sum(COUNT_WEIGHTS.values()), sum(MULT_WEIGHTS.values())
    mean_count = F(sum(c * w for c, w in COUNT_WEIGHTS.items()), n_w)
    mean_mult = F(sum(m * w for m, w in MULT_WEIGHTS.items()), m_w)
    p_struck = mean_count / E.POCKETS                    # a given number, by symmetry
    straight = (1 - p_struck) * (STRAIGHT_PAYS + 1) + p_struck * mean_mult
    assert straight / E.POCKETS == F(36, 37), straight / E.POCKETS
    for key in E.SPOTS:
        if straight_number(key) is None:
            back = sum(F(payout(key, 1000, r, {}), 1000) for r in range(E.POCKETS)) / E.POCKETS
            assert back == F(36, 37), (key, back)
    assert pays("n17") == 29 and pays("sp1-2") == 17 and pays("red") == 1
    assert payout("n17", 10, 17, {17: 500}) == 5000 and payout("n17", 10, 17, {3: 500}) == 300
    assert payout("n17", 10, 3, {17: 500}) == 0 and payout("sp17-20", 10, 17, {17: 500}) == 180
    for _ in range(2000):
        s = strike()
        assert 1 <= len(s) <= 5 and all(0 <= n <= 36 and m in MULT_WEIGHTS for n, m in s.items())
    p500 = F(MULT_WEIGHTS[500], m_w)
    no500 = sum(F(w, n_w) * (1 - p500) ** c for c, w in COUNT_WEIGHTS.items())
    var_l = (1 - p_struck) * (STRAIGHT_PAYS + 1) ** 2 + p_struck * F(sum(m * m * w for m, w in MULT_WEIGHTS.items()), m_w)
    var_l = var_l / E.POCKETS - F(36, 37) ** 2
    var_p = F(36 ** 2, 37) - F(36, 37) ** 2
    print(f"every spot returns 36/37 = {36 / 37:.4%}")
    print(f"numbers struck per round: {float(mean_count):.2f} on average; a given number {float(p_struck):.2%}")
    print(f"average multiplier {float(mean_mult):.0f}x; a 500x somewhere: 1 in {float(1 / (1 - no500)):.1f} rounds")
    print(f"one straight up wins 500x: 1 in {float(1 / (F(1, 37) * p_struck * p500)):,.0f} rounds")
    print(f"swing per straight up (std dev per 1 staked): {float(var_l) ** .5:.1f} (plain roulette {float(var_p) ** .5:.1f})")


if __name__ == "__main__":
    _check()
