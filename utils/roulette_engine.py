"""European roulette (single zero): the wheel, every bet spot on the table and the called bets.

Used by the live roulette in the Activity (activity/roulette.py). The page draws the same table and sends spot keys;
everything a bet covers and pays is decided here, so a page can't invent a spot or a payout.

Spot keys (the same on the page):
  n0..n36            straight up                                 35:1
  sp<a>-<b>          split of two touching numbers (0/1, 0/2, 0/3 too)  17:1
  st<c>              street: the three numbers of column c (1-12)  11:1
  tr1, tr2           trios 0·1·2 and 0·2·3                         11:1
  co<n>              corner n, n+1, n+3, n+4                         8:1
  ff                 first four 0·1·2·3                              8:1
  sl<c>              six line: streets c and c+1                     5:1
  col1..col3         columns (col1 = 1, 4, ... 34)                   2:1
  doz1..doz3         dozens                                          2:1
  red black odd even low high                                        1:1
Every bet returns 36/37 (97.3%) on average. With La Partage, an even-money bet gets half its stake back when the
ball lands on zero, which makes those return 98.65%.

Called bets (the page's Special bets and Racetrack tabs) are sets of ordinary chips on these spots; see CALLS,
finale() and neighbours().
"""
from __future__ import annotations

from dataclasses import dataclass

from utils.rng import rng

ORDER = (0, 32, 15, 19, 4, 21, 2, 25, 17, 34, 6, 27, 13, 36, 11, 30, 8, 23, 10, 5, 24, 16, 33, 1, 20, 14, 31, 9, 22,
         18, 29, 7, 28, 12, 35, 3, 26)
POCKETS = len(ORDER)   # 37
REDS = frozenset((1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36))
EVEN_MONEY = ("red", "black", "odd", "even", "low", "high")


def colour(n: int) -> str:
    return "green" if n == 0 else "red" if n in REDS else "black"


@dataclass(frozen=True)
class Spot:
    key: str
    nums: frozenset
    pays: int          # winnings per 1 staked (35 for a straight up)
    name: str


def _spots() -> dict[str, Spot]:
    out: dict[str, Spot] = {}

    def add(key: str, nums, pays: int, name: str) -> None:
        out[key] = Spot(key, frozenset(nums), pays, name)

    for n in range(37):
        add(f"n{n}", (n,), 35, str(n))
    for n in range(1, 37):
        if n % 3:
            add(f"sp{n}-{n + 1}", (n, n + 1), 17, f"split {n}/{n + 1}")
        if n <= 33:
            add(f"sp{n}-{n + 3}", (n, n + 3), 17, f"split {n}/{n + 3}")
    for n in (1, 2, 3):
        add(f"sp0-{n}", (0, n), 17, f"split 0/{n}")
    for c in range(1, 13):
        add(f"st{c}", range(3 * c - 2, 3 * c + 1), 11, f"street {3 * c - 2}–{3 * c}")
    for c in range(1, 12):
        add(f"sl{c}", range(3 * c - 2, 3 * c + 4), 5, f"six line {3 * c - 2}–{3 * c + 3}")
    for n in range(1, 33):
        if n % 3:
            add(f"co{n}", (n, n + 1, n + 3, n + 4), 8, f"corner {n}·{n + 1}·{n + 3}·{n + 4}")
    add("tr1", (0, 1, 2), 11, "trio 0·1·2")
    add("tr2", (0, 2, 3), 11, "trio 0·2·3")
    add("ff", (0, 1, 2, 3), 8, "first four")
    for k in (1, 2, 3):
        add(f"col{k}", range(k, 37, 3), 2, f"column {k}")
        add(f"doz{k}", range(12 * k - 11, 12 * k + 1), 2, ("1st", "2nd", "3rd")[k - 1] + " dozen")
    nums = range(1, 37)
    add("red", [n for n in nums if n in REDS], 1, "red")
    add("black", [n for n in nums if n not in REDS], 1, "black")
    add("odd", [n for n in nums if n % 2], 1, "odd")
    add("even", [n for n in nums if not n % 2], 1, "even")
    add("low", range(1, 19), 1, "1–18")
    add("high", range(19, 37), 1, "19–36")
    return out


SPOTS: dict[str, Spot] = _spots()


# Called bets: (spot, chips) per bet. Neighbours and finales are worked out by neighbours() and finale().
CALLS: dict[str, tuple[str, tuple[tuple[str, int], ...]]] = {
    "snake": ("Snake", tuple((f"n{n}", 1) for n in (1, 5, 9, 12, 14, 16, 19, 23, 27, 30, 32, 34))),
    "voisins": ("Voisins du zéro", (("tr2", 2), ("sp4-7", 1), ("sp12-15", 1), ("sp18-21", 1), ("sp19-22", 1),
                                    ("sp32-35", 1), ("co25", 2))),
    "tiers": ("Tiers du cylindre", tuple((k, 1) for k in ("sp5-8", "sp10-11", "sp13-16", "sp23-24", "sp27-30",
                                                           "sp33-36"))),
    "orph": ("Orphelins", tuple((k, 1) for k in ("n1", "sp6-9", "sp14-17", "sp17-20", "sp31-34"))),
    "zero": ("Jeu zéro", tuple((k, 1) for k in ("sp0-3", "sp12-15", "sp32-35", "n26"))),
    "redsp": ("Red splits", tuple((k, 1) for k in ("sp9-12", "sp16-19", "sp18-21", "sp27-30"))),
    "blksp": ("Black splits", tuple((k, 1) for k in ("sp8-11", "sp10-11", "sp10-13", "sp17-20", "sp26-29",
                                                      "sp28-29", "sp28-31"))),
    "ff": ("First four", (("ff", 1),)),
    "col1": ("Column 1", (("col1", 1),)), "col2": ("Column 2", (("col2", 1),)), "col3": ("Column 3", (("col3", 1),)),
    "c12": ("Columns 1 + 2", (("col1", 1), ("col2", 1))), "c23": ("Columns 2 + 3", (("col2", 1), ("col3", 1))),
    "d12": ("Dozens 1 + 2", (("doz1", 1), ("doz2", 1))), "d23": ("Dozens 2 + 3", (("doz2", 1), ("doz3", 1))),
    "d13": ("Dozens 1 + 3", (("doz1", 1), ("doz3", 1))),
}
NEIGHBOURS_MAX = 4


def neighbours(n: int, width: int) -> list[tuple[str, int]]:
    """A number and `width` numbers either side of it on the wheel, straight up."""
    i = ORDER.index(n)
    return [(f"n{ORDER[(i + d) % POCKETS]}", 1) for d in range(-width, width + 1)]


def finale(d: int) -> list[tuple[str, int]]:
    """Finale en plein: every number ending in the digit d, straight up."""
    return [(f"n{n}", 1) for n in range(37) if n % 10 == d]


def call(name: str, width: int = 2) -> tuple[str, list[tuple[str, int]]] | None:
    """A called bet by its page name: snake, voisins, ..., fin0..fin9, nb<number> (with width). None if unknown."""
    if name in CALLS:
        label, chips = CALLS[name]
        return label, list(chips)
    if name.startswith("fin") and name[3:].isdigit() and len(name) == 4:
        return f"Finale {name[3]}", finale(int(name[3]))
    if name.startswith("nb") and name[2:].isdigit():
        n = int(name[2:])
        if 0 <= n <= 36 and 1 <= width <= NEIGHBOURS_MAX:
            return f"{n} and neighbours ±{width}", neighbours(n, width)
    return None


def spin() -> int:
    """The winning number (the bot's secure RNG)."""
    return rng.randrange(POCKETS)


def payout(key: str, stake: int, result: int, la_partage: bool = False) -> int:
    """What a bet returns (stake included): stake x (pays + 1) on a win, half the stake back on an even-money bet
    that loses to zero with La Partage, otherwise 0."""
    spot = SPOTS[key]
    if result in spot.nums:
        return stake * (spot.pays + 1)
    if la_partage and result == 0 and key in EVEN_MONEY:
        return stake // 2
    return 0


def max_stake(key: str, max_win: int) -> int:
    """The most that can go on one spot when a spot's winnings are capped at max_win (0: no cap)."""
    return max_win // SPOTS[key].pays if max_win else 0


def _check() -> None:
    """python -m utils.roulette_engine: checks every spot and called bet and prints what they return."""
    from fractions import Fraction
    assert len(SPOTS) == 37 + 57 + 3 + 12 + 11 + 22 + 2 + 1 + 6 + 6, len(SPOTS)
    for key, spot in SPOTS.items():
        back = sum(Fraction(payout(key, 1000, r), 1000) for r in range(POCKETS)) / POCKETS
        assert back == Fraction(36, 37), (key, back)
        assert len(spot.nums) * (spot.pays + 1) == 36, key
    for key in EVEN_MONEY:
        back = sum(Fraction(payout(key, 1000, r, la_partage=True), 1000) for r in range(POCKETS)) / POCKETS
        assert back == Fraction(73, 74), (key, back)
    for name, (label, chips) in CALLS.items():
        assert all(k in SPOTS for k, _ in chips), name
    for n in range(37):
        for w in range(1, NEIGHBOURS_MAX + 1):
            assert len({k for k, _ in call(f"nb{n}", w)[1]}) == 2 * w + 1
    sizes = {name: len({n for k, _ in chips for n in SPOTS[k].nums}) for name, (_, chips) in CALLS.items()}
    assert sizes["voisins"] == 17 and sizes["tiers"] == 12 and sizes["orph"] == 8 and sizes["zero"] == 7, sizes
    assert sizes["snake"] == 12 and sizes["blksp"] == 10 and sizes["redsp"] == 8, sizes
    assert call("bogus") is None and call("nb37") is None and call("nb5", 5) is None and call("fin10") is None
    print(f"{len(SPOTS)} spots, each returns 36/37 = {36 / 37:.4%}; even money with La Partage {73 / 74:.4%}")
    print("called bets:", ", ".join(f"{CALLS[n][0]} ({s} numbers)" for n, s in sizes.items()))


if __name__ == "__main__":
    _check()
