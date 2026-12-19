"""Easy Hold'em: Texas Hold'em against the dealer with one decision per hand (the Casino Hold'em rules).

Used by both ways of playing, so they can't drift apart: /holdem in chat (cogs/holdem.py) and the live tables in the
Activity (activity/holdem.py).

A hand:
  1. The player bets an ante, and may add the AA Bonus side bet (at most the ante).
  2. The player and the dealer get two cards each (the dealer's face down) and the flop comes out.
  3. The player folds (the ante is lost) or calls: a second bet of CALL_MULT (2) times the ante.
  4. The turn and the river come out and the dealer turns over. Best five of seven cards wins.
The dealer qualifies with a pair of 4s or better (QUALIFY_PAIR).
  - Dealer doesn't qualify: the ante is paid from ANTE_PAYS, the call is returned.
  - Dealer qualifies and the player wins: the ante is paid from ANTE_PAYS, the call pays 1:1.
  - A tie returns the ante and the call; a loss loses both.
The AA Bonus is decided by the player's two cards and the flop alone (AA_PAYS), and is paid whether they call or fold.

Payback of everything bet, measured with this module (sim_holdem below, 2 million hands): always calling about 97.4%,
following `advice` about 98.9% (it folds about 1 hand in 5), perfect play about 99.2% (an edge of 2.16% of the ante,
the published figure). The AA Bonus returns about 93.7%. The dealer qualifies in 75.8% of hands.
"""
from __future__ import annotations

from collections import Counter

from utils.cards import Card, new_deck
from utils.hand_eval import Score, best_hand

CALL_MULT = 2
QUALIFY_PAIR = 4          # the dealer needs a pair of these or better

# hand categories, from utils.hand_eval's scores (0 high card .. 8 straight flush) plus 9 for a royal flush
ROYAL = 9
NAMES = ["High card", "Pair", "Two pair", "Three of a kind", "Straight", "Flush", "Full house", "Four of a kind",
         "Straight flush", "Royal flush"]
# the ante pays this many to 1 with these hands; anything else wins 1:1
ANTE_PAYS = {ROYAL: 100, 8: 20, 7: 10, 6: 3, 5: 2}
# the AA Bonus (the player's two cards and the flop): a pair of aces or better
AA_PAYS = {ROYAL: 100, 8: 50, 7: 40, 6: 30, 5: 20, 4: 7, 3: 7, 2: 7}
AA_ACES = 7               # a pair of aces
AA_NAMES = {**{k: NAMES[k] for k in AA_PAYS}, "aces": "Pair of aces"}


def category(score: Score) -> int:
    return ROYAL if score[0] == 8 and score[1][0] == 14 else score[0]


def name(score: Score) -> str:
    return NAMES[category(score)]


PLURAL = {11: "jacks", 12: "queens", 13: "kings", 14: "aces"}


def describe(score: Score) -> str:
    """The hand in words, for sentences: "a pair of 9s", "two pair", "a flush", "high card"."""
    cat = category(score)
    if cat == 1:
        r = score[1][0]
        return f"a pair of {PLURAL.get(r, f'{r}s')}"
    if cat in (0, 2, 3, 7):
        return NAMES[cat].lower()
    return f"a {NAMES[cat].lower()}"


def ante_mult(score: Score) -> int:
    return ANTE_PAYS.get(category(score), 1)


def qualifies(score: Score) -> bool:
    return score[0] >= 2 or (score[0] == 1 and score[1][0] >= QUALIFY_PAIR)


def aa_bonus(hole: list[Card], flop: list[Card]) -> tuple[str | None, int]:
    """The AA Bonus result for these five cards: (what it is, how many to 1), or (None, 0)."""
    score, _ = best_hand(hole + flop)
    cat = category(score)
    if cat in AA_PAYS:
        return NAMES[cat], AA_PAYS[cat]
    if cat == 1 and score[1][0] == 14:
        return AA_NAMES["aces"], AA_ACES
    return None, 0


def _draws(cards: list[Card]) -> tuple[bool, bool]:
    """(four to a flush, four to a straight) among these cards."""
    flush = max(Counter(c.suit for c in cards).values()) >= 4
    ranks = {c.rank for c in cards} | ({1} if any(c.rank == 14 for c in cards) else set())
    straight = any(len(ranks & set(range(lo, lo + 5))) >= 4 for lo in range(1, 11))
    return flush, straight


def advice(hole: list[Card], flop: list[Card]) -> tuple[str, str]:
    """A simple rule that plays close to perfect (about 98.9% against 99.2%): ("call" | "fold", the reason in a few
    words). Tuned on 1.6 million simulated hands, by what calling is worth for each kind of hand:
      - call with two pair or better, a pair that uses one of your cards, or four to a flush or a straight;
      - a pair that's only on the board: call with a 10 or higher in your hand;
      - nothing: call with a queen or higher, or a 10 or a jack with a 4 or higher beside it."""
    score, _ = best_hand(hole + flop)
    hi, lo = sorted((c.rank for c in hole), reverse=True)
    if score[0] >= 2:
        return "call", f"you have {NAMES[category(score)].lower()}"
    flush, straight = _draws(hole + flop)
    if score[0] == 1 and score[1][0] in (hole[0].rank, hole[1].rank):
        return "call", "you have a pair"
    if flush:
        return "call", "four to a flush"
    if straight:
        return "call", "four to a straight"
    if score[0] == 1:
        if hi >= 10:
            return "call", "the pair is on the board, but you have a 10 or higher"
        return "fold", "the pair is on the board and your cards are small"
    if hi >= 12:
        return "call", "a queen or higher in your hand"
    if hi >= 10 and lo >= 4:
        return "call", "a 10 or a jack with a decent second card"
    return "fold", "no pair, no draw and small cards"


class Result:
    """How a called (or folded) hand ends. Amounts are what comes back (stake included); 0 is lost."""

    def __init__(self, ante: int, called: bool, hole: list[Card], board: list[Card], dealer: list[Card]):
        self.ante = ante
        self.called = called
        self.call = ante * CALL_MULT if called else 0
        self.player, self.player_cards = best_hand(hole + board)
        self.dealer, self.dealer_cards = best_hand(dealer + board)
        self.qualifies = qualifies(self.dealer)
        self.mult = ante_mult(self.player)
        if not called:
            self.outcome, self.ante_back, self.call_back = "fold", 0, 0
        elif not self.qualifies:
            self.outcome, self.ante_back, self.call_back = "no_qualify", ante * (self.mult + 1), self.call
        elif self.player > self.dealer:
            self.outcome, self.ante_back, self.call_back = "win", ante * (self.mult + 1), self.call * 2
        elif self.player == self.dealer:
            self.outcome, self.ante_back, self.call_back = "tie", ante, self.call
        else:
            self.outcome, self.ante_back, self.call_back = "lose", 0, 0

    @property
    def back(self) -> int:
        return self.ante_back + self.call_back

    @property
    def player_name(self) -> str:
        return name(self.player)

    @property
    def dealer_name(self) -> str:
        return name(self.dealer)

    def line(self) -> str:
        """What happened, in one short sentence."""
        if self.outcome == "fold":
            return "Folded"
        if self.outcome == "no_qualify":
            return (f"The dealer doesn't qualify: the ante pays {self.mult}:1, the call is returned")
        if self.outcome == "win":
            return f"You win with {describe(self.player)} against {describe(self.dealer)}: ante {self.mult}:1, call 1:1"
        if self.outcome == "tie":
            return "A tie: the ante and the call are returned"
        return f"The dealer wins with {describe(self.dealer)}"


def aa_payout(stake: int, mult: int, double: bool = False) -> int:
    """What a winning AA Bonus returns (stake and winnings, doubled when side bets pay double)."""
    return stake * (mult + 1) * (2 if double else 1) if mult else 0


def deal() -> tuple[list[Card], list[Card], list[Card]]:
    """A fresh deck for one hand: (player's two cards, the five board cards, the dealer's two cards)."""
    deck = new_deck()
    return [deck.pop(), deck.pop()], [deck.pop() for _ in range(5)], [deck.pop(), deck.pop()]


def sim_holdem(hands: int, strategy: str = "advice", seed: int = 1) -> dict:
    """Measures the payback (testing aid): strategy "advice" or "call" (always call). Returns the fractions."""
    import random
    r = random.Random(seed)
    deck = [Card(rank, s) for s in "♠♥♦♣" for rank in range(2, 15)]
    staked = back = aa_back = folds = nq = 0
    for _ in range(hands):
        d = r.sample(deck, 9)
        hole, board, dealer = d[:2], d[2:7], d[7:9]
        _, m = aa_bonus(hole, board[:3])
        aa_back += aa_payout(1, m)
        call = strategy == "call" or advice(hole, board[:3])[0] == "call"
        res = Result(1, call, hole, board, dealer)
        staked += 1 + res.call
        back += res.back
        folds += not call
        nq += call and not res.qualifies
    return {"rtp": back / staked, "edge_per_ante": (staked - back) / hands, "fold": folds / hands,
            "aa_rtp": aa_back / hands, "no_qualify": nq / max(1, hands - folds)}
