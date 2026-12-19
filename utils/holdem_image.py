"""Draws an Easy Hold'em hand (/holdem in chat) as a PNG: the dealer's cards at the top, the board in the middle and
the player's cards at the bottom, on the poker table's green felt. Uses utils/table_image.py's cards, fonts and colours.

Plain data in (cards as (rank name, suit) tuples), so it can run in a worker thread.
"""
import io

from PIL import Image, ImageDraw

from utils.table_image import (FELT, FELT_LINE, GOLD, GREEN, GREY, K, RAIL, RAIL_EDGE, WHITE, box, draw_card,
                               draw_empty_slot, font, s, text)

W, H = 760, 500
CW, CH = 74, 104           # card size
GAP = 10
SOFT = (200, 225, 210)
RED_TEXT = (255, 120, 120)


def _row(d, cards, y, hidden: int = 0, slots: int = 0, lit=()):
    """Cards centred on the table at height y; `hidden` face-down cards, then empty slots up to `slots`."""
    n = max(len(cards) + hidden, slots)
    x0 = W / 2 - (n * CW + (n - 1) * GAP) / 2
    for i in range(n):
        x = x0 + i * (CW + GAP)
        if i < len(cards):
            if cards[i] in lit:
                d.rounded_rectangle(box(x - 4, y - 4, x + CW + 4, y + CH + 4), radius=s(12), outline=GOLD, width=s(4))
            draw_card(d, x, y, CW, CH, cards[i])
        elif i < len(cards) + hidden:
            draw_card(d, x, y, CW, CH, None)
        else:
            draw_empty_slot(d, x, y, CW, CH)


def render(hole, board, dealer, *, dealer_hidden: bool, player_label: str = "", dealer_label: str = "",
           banner: str = "", banner_good: bool | None = None, lit=()) -> bytes:
    """hole: the player's 2 cards; board: the board cards out so far (3 or 5); dealer: the dealer's cards (shown only
    when dealer_hidden is False); lit: the cards of the winning hand, outlined in gold."""
    img = Image.new("RGB", (W * K, H * K), (14, 18, 26))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle(box(6, 6, W - 6, H - 6), radius=s(70), fill=RAIL_EDGE)
    d.rounded_rectangle(box(12, 12, W - 12, H - 12), radius=s(64), fill=RAIL)
    d.rounded_rectangle(box(26, 26, W - 26, H - 26), radius=s(52), fill=FELT, outline=FELT_LINE, width=s(3))
    lit = set(lit)

    text(d, W / 2, 46, "DEALER" + (f" · {dealer_label}" if dealer_label else ""), font("bold", 17), SOFT)
    if dealer_hidden:
        _row(d, [], 62, hidden=2)
    else:
        _row(d, dealer, 62, lit=lit)

    _row(d, board, 183, slots=5, lit=lit)
    if banner:
        color = WHITE if banner_good is None else (GREEN if banner_good else RED_TEXT)
        f = font("bold", 22)
        tw = d.textlength(banner, font=f) / K
        d.rounded_rectangle(box(W / 2 - tw / 2 - 16, 296, W / 2 + tw / 2 + 16, 330), radius=s(17), fill=(10, 40, 26))
        text(d, W / 2, 313, banner, f, color)

    _row(d, hole, 340, lit=lit)
    text(d, W / 2, 464, "YOU" + (f" · {player_label}" if player_label else ""), font("bold", 17),
         GOLD if player_label else SOFT)

    out = img.resize((W, H), Image.LANCZOS)
    buf = io.BytesIO()
    out.save(buf, "PNG", optimize=True)
    return buf.getvalue()
