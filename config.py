"""Loads bot configuration from the .env file."""
import os

from dotenv import load_dotenv

load_dotenv()


def _int_list(name: str) -> set[int]:
    raw = os.getenv(name, "")
    return {int(x) for x in raw.replace(" ", "").split(",") if x.strip().isdigit()}


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw.lstrip("-").isdigit() else default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "").strip())
    except ValueError:
        return default


TOKEN = os.getenv("DISCORD_TOKEN", "").strip()
GUILD_ID = _int("GUILD_ID", 0) or None

ADMIN_USER_IDS = _int_list("ADMIN_USER_IDS")
ADMIN_ROLE_IDS = _int_list("ADMIN_ROLE_IDS")
GAMBLING_CHANNEL_IDS = _int_list("GAMBLING_CHANNEL_IDS")

STARTING_BALANCE = _int("STARTING_BALANCE", 20000)
DAILY_AMOUNT = _int("DAILY_AMOUNT", 400)
DAILY_COOLDOWN = 24 * 60 * 60
MIN_BET = _int("MIN_BET", 10)

# Restart: a player whose balance drops below MIN_BET can press a button RESTART_PRESSES times
# to get RESTART_AMOUNT credits. Not available for RESTART_PAY_BLOCK_SECONDS after sending credits
# with /pay, so nobody can farm restarts by giving their credits away (0 = restarts are never locked).
RESTART_AMOUNT = _int("RESTART_AMOUNT", 500)
RESTART_PRESSES = max(1, _int("RESTART_PRESSES", 1))
RESTART_PAY_BLOCK = max(0, _int("RESTART_PAY_BLOCK_SECONDS", 3600))  # in seconds
# /pay: after paying someone, a player can't pay that same person again for this many seconds (0 = no limit).
PAY_COOLDOWN = max(0, _int("PAY_COOLDOWN_SECONDS", 3600))
MAX_BET = _int("MAX_BET", 0)  # 0 = unlimited
# Live blackjack: tables above the standard minimum bets (beyond 500M: 1B, 2.5B, 5B, ... without end) can be opened by
# a player whose balance is at least this many times the table's minimum bet.
BLACKJACK_TABLE_UNLOCK = max(1, _int("BLACKJACK_TABLE_UNLOCK", 20))
# The biggest bet a slot bonus buy can be played at (a buy costs its price times the bet), in the Activity and the
# chat slots alike. Paid spins go up to MAX_BET. 0 = no limit.
BUY_MAX_BET = max(0, _int("BUY_MAX_BET", 100_000_000))

HOUSE_EDGE = min(max(_float("HOUSE_EDGE", 0.02), 0.0), 0.5)
POKER_RAKE = min(max(_float("POKER_RAKE", 0.0), 0.0), 0.5)
# Average share of bets the Cosmic Lab slot pays back (0.99 = 99%). Separate from HOUSE_EDGE.
SLOTS_RTP = min(max(_float("SLOTS_RTP", 0.99), 0.5), 1.2)
# SLOTS_BUYS=0 hides Cosmic Lab's bonus buy (the buy option of /slots).
SLOTS_BUYS = os.getenv("SLOTS_BUYS", "1").strip().lower() not in ("0", "false", "no", "off")
# Average share of bets the Banger Bash slot pays back (chat command and Activity alike).
BANGER_RTP = min(max(_float("BANGER_RTP", 0.99), 0.5), 1.2)
# BANGER_BUYS=0 hides Banger Bash's bonus buys (in the Activity and the chat version).
BANGER_BUYS = os.getenv("BANGER_BUYS", "1").strip().lower() not in ("0", "false", "no", "off")
# /bangerbash opens Banger Bash in the Activity. Set to 1 to make it play in the text channel instead (the older
# chat version, with a bet option), as it did before.
BANGERBASH_IN_CHAT = os.getenv("BANGERBASH_IN_CHAT", "0").strip().lower() in ("1", "true", "yes", "on")
# Reef Rush (the 7x7 cluster slot in the Activity): off until REEF_RUSH_ENABLED=1, so it stays out of the game menu
# and /casino until it's switched on. REEF_RTP is its average payback (0.99 = 99%).
REEF_RUSH_ENABLED = os.getenv("REEF_RUSH_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")
REEF_RTP = min(max(_float("REEF_RTP", 0.99), 0.5), 1.2)
# REEF_BUYS=0 hides Reef Rush's bonus buys.
REEF_BUYS = os.getenv("REEF_BUYS", "1").strip().lower() not in ("0", "false", "no", "off")
# Raccoon Heist (the 8x8 vault raid slot in the Activity): off until RACCOON_HEIST_ENABLED=1, like Reef Rush.
# HEIST_RTP is its average payback (0.99 = 99%), for paid spins and every bonus buy alike. HEIST_BUYS=0 hides the
# bonus buys.
RACCOON_HEIST_ENABLED = os.getenv("RACCOON_HEIST_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")
HEIST_RTP = min(max(_float("HEIST_RTP", 0.99), 0.5), 1.2)
HEIST_BUYS = os.getenv("HEIST_BUYS", "1").strip().lower() not in ("0", "false", "no", "off")
# The name players see for lightning roulette (the live roulette where struck numbers pay up to 500x): its page,
# lobby card, /casino option and stats all use this.
LIGHTNING_ROULETTE_NAME = (os.getenv("LIGHTNING_ROULETTE_NAME", "").strip() or "Storm Roulette")[:40]

LOTTERY_TICKET_PRICE = _int("LOTTERY_TICKET_PRICE", 100)
LOTTERY_INTERVAL = _int("LOTTERY_INTERVAL_HOURS", 24) * 60 * 60
# Credits the bank (the house) adds to every lottery draw's jackpot, on top of the ticket sales. Only paid out when
# a round sold tickets; a round without tickets has no draw, and the bonus doesn't carry over (0 = no bonus).
LOTTERY_BANK_BONUS = max(0, _int("LOTTERY_BANK_BONUS", 0))

# Cockfight: your chicken's win chance starts at COCKFIGHT_BASE_CHANCE and grows by COCKFIGHT_CHANCE_STEP
# with every fight it wins, up to COCKFIGHT_MAX_CHANCE. A win pays 2x minus the house edge; a loss kills it.
COCKFIGHT_BASE_CHANCE = min(max(_float("COCKFIGHT_BASE_CHANCE", 0.5), 0.01), 0.99)
COCKFIGHT_CHANCE_STEP = min(max(_float("COCKFIGHT_CHANCE_STEP", 0.01), 0.0), 0.5)
COCKFIGHT_MAX_CHANCE = min(max(_float("COCKFIGHT_MAX_CHANCE", 0.7), COCKFIGHT_BASE_CHANCE), 0.99)

# Shop: default prices. Mute and deafen share the "voice" prices. Admins can override them per server with
# /config shop-price; a price of 0 takes that option off sale.
SHOP_PRICES = {
    "chicken": _int("SHOP_CHICKEN_PRICE", 1000),
    "disconnect": _int("SHOP_DISCONNECT_PRICE", 5000),
    "voice1": _int("SHOP_VOICE_1MIN_PRICE", 1000),
    "voice5": _int("SHOP_VOICE_5MIN_PRICE", 4000),
    "timeout5": _int("SHOP_TIMEOUT_5MIN_PRICE", 8000),
    "timeout15": _int("SHOP_TIMEOUT_15MIN_PRICE", 20000),
    "timeout30": _int("SHOP_TIMEOUT_30MIN_PRICE", 35000),
    "nickname": _int("SHOP_NICKNAME_PRICE", 10000),
    "randomkick": _int("SHOP_RANDOMKICK_PRICE", 2500),
}
# Shop prices grow with the buyer's wealth (balance + credits in play): each option costs this percent of it,
# but never less than its price above. 0 = always the flat price (the chicken).
SHOP_SHARES = {
    "chicken": _float("SHOP_CHICKEN_SHARE", 0),
    "disconnect": _float("SHOP_DISCONNECT_SHARE", 13),
    "voice1": _float("SHOP_VOICE_1MIN_SHARE", 3),
    "voice5": _float("SHOP_VOICE_5MIN_SHARE", 10),
    "timeout5": _float("SHOP_TIMEOUT_5MIN_SHARE", 21),
    "timeout15": _float("SHOP_TIMEOUT_15MIN_SHARE", 51),
    "timeout30": _float("SHOP_TIMEOUT_30MIN_SHARE", 90),
    "nickname": _float("SHOP_NICKNAME_SHARE", 26),
    "randomkick": _float("SHOP_RANDOMKICK_SHARE", 6),
}
# A random kick fires at a random moment between 0 and this many seconds after it is bought.
RANDOM_KICK_MAX_DELAY = max(0, _int("RANDOM_KICK_MAX_DELAY", 300))

# Spin Frenzy (the Discord Activity in voice calls). The bot runs a small web server for it on
# ACTIVITY_HOST:ACTIVITY_PORT, which has to be reachable over HTTPS (see the README, e.g. with a Cloudflare Tunnel).
# DISCORD_CLIENT_SECRET is the OAuth2 client secret from the Developer Portal; players can't sign in without it.
ACTIVITY_ENABLED = os.getenv("ACTIVITY_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")
ACTIVITY_HOST = os.getenv("ACTIVITY_HOST", "127.0.0.1").strip() or "127.0.0.1"
ACTIVITY_PORT = _int("ACTIVITY_PORT", 8765)
DISCORD_CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET", "").strip()
# The casino on a website as well, with "Log in with Discord" (activity/weblogin.py): its public https:// address,
# e.g. https://casino.example.com. Empty = the games only open inside Discord. Servers opt in with /config website.
WEB_LOGIN_URL = os.getenv("WEB_LOGIN_URL", "").strip().rstrip("/")
if WEB_LOGIN_URL and not WEB_LOGIN_URL.startswith("https://"):
    WEB_LOGIN_URL = ""   # the login cookie only works over HTTPS
# The live blackjack dealer's voice, made on this machine from this voice model: Kokoro (kokoro-v1.0.fp16.onnx, or the
# bigger kokoro-v1.0.onnx, with voices-v1.0.bin next to it, pip install kokoro-onnx) or any Piper model (pip install piper-tts). Empty turns the
# server voice off (devices with their own speech voices still speak; Android's Discord app doesn't).
DEALER_VOICE_MODEL = os.getenv("DEALER_VOICE_MODEL", "voices/kokoro-v1.0.fp16.onnx").strip()
# Which Kokoro speaker (af_heart, af_bella, bf_emma, ...). Piper models have one voice and ignore this.
DEALER_VOICE_NAME = os.getenv("DEALER_VOICE_NAME", "af_heart").strip()
# Average share of bets Spin Frenzy pays back on the number spots 1, 2, 5 and 10 (0.97 = 97%)
SPIN_FRENZY_RTP = min(max(_float("SPIN_FRENZY_RTP", 0.97), 0.85), 1.0)
# Average share of bets paid back on the bonus spots (1.0 = break-even). The prize tables are reshaped to hit it.
SPIN_FRENZY_BONUS_PAYBACK = min(max(_float("SPIN_FRENZY_BONUS_PAYBACK", 1.0), 0.85), 1.25)
# How much more often bonus segments win than their share of the wheel (1 = fair share, 1.8 = almost twice as often).
# From about 1.9 the prizes can't be made small enough any more to keep the payback above.
SPIN_FRENZY_BONUS_WEIGHT = min(max(_float("SPIN_FRENZY_BONUS_WEIGHT", 1.5), 1.0), 1.8)
SPIN_FRENZY_BET_SECONDS = min(max(_int("SPIN_FRENZY_BET_SECONDS", 15), 8), 60)
# Most a single bet can win, as a multiple of that bet (0 = no limit)
SPIN_FRENZY_MAX_WIN = max(0, _int("SPIN_FRENZY_MAX_WIN", 10000))

DATABASE_PATH = os.getenv("DATABASE_PATH", "gamble.db").strip() or "gamble.db"

# Admin panel: a website for the bot's owner (stats, every player's balance, editing balances) served by the bot on
# ADMIN_PANEL_HOST:ADMIN_PANEL_PORT. Off until ADMIN_PANEL_ENABLED=1, and it won't start without a password. From
# outside your home network, reach it only through a private network such as Tailscale; never a public tunnel.
ADMIN_PANEL_ENABLED = os.getenv("ADMIN_PANEL_ENABLED", "0").strip().lower() in ("1", "true", "yes", "on")
ADMIN_PANEL_HOST = os.getenv("ADMIN_PANEL_HOST", "127.0.0.1").strip() or "127.0.0.1"
ADMIN_PANEL_PORT = _int("ADMIN_PANEL_PORT", 8780)
ADMIN_PANEL_PASSWORD = os.getenv("ADMIN_PANEL_PASSWORD", "").strip()
# Besides the password, the bot's owner (and the members of its Developer Portal team) can sign in with Discord.
# ADMIN_PANEL_USERS lets more people in that way: Discord user IDs, separated by commas.
ADMIN_PANEL_USERS = _int_list("ADMIN_PANEL_USERS")
# Where the password works: on (everywhere), local (only at home; away, through Tailscale say, only Discord sign-in)
# or off (only Discord sign-in). The password still signs the sessions, so it stays required.
ADMIN_PANEL_PASSWORD_LOGIN = os.getenv("ADMIN_PANEL_PASSWORD_LOGIN", "on").strip().lower() or "on"
# The panel's sign-in history and "sign out everywhere" state.
ADMIN_PANEL_STATE = os.getenv("ADMIN_PANEL_STATE", "admin_panel_state.json").strip() or "admin_panel_state.json"

CURRENCY = "credits"
COIN = "🪙"

# Logging: console level (DEBUG, INFO, WARNING). The log file in LOG_DIR always records DEBUG detail.
LOG_LEVEL = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
LOG_DIR = os.getenv("LOG_DIR", "logs").strip() or "logs"
