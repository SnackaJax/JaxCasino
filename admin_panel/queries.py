"""Read-only queries behind the admin panel's pages. Writes go through Database.admin_edit and
Database.reset_economy (database.py)."""
from __future__ import annotations

import datetime
import time

import config
from database import Database, after_stats_reset
from utils.bignum import to_int

PERIODS = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400, "all": 0}
# days shown in the per-day chart for each period
CHART_DAYS = {"24h": 14, "7d": 14, "30d": 30, "all": 90}
BALANCE_SLACK = 0.05      # seconds a balance may be logged after the game it belongs to (activity)


async def _all(db: Database, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in await db.stats_conn.execute_fetchall(sql, params)]


async def _one(db: Database, sql: str, params: tuple = ()) -> dict:
    cur = await db.stats_conn.execute(sql, params)
    row = await cur.fetchone()
    return dict(row) if row else {}


async def guild_ids(db: Database) -> dict[int, int]:
    """Every server that has players, with its number of players."""
    return {r["guild_id"]: r["n"] for r in
            await _all(db, "SELECT guild_id, COUNT(*) AS n FROM users GROUP BY guild_id")}


async def player_exists(db: Database, guild_id: int, user_id: int) -> bool:
    return bool(await _one(db, "SELECT 1 AS x FROM users WHERE guild_id=? AND user_id=?", (guild_id, user_id)))


# Time played, worked out from when a player's games happened: the time between two rounds counts, unless it's longer
# than PLAY_BREAK (then it was a break); the first round after a break, or a lone round, counts as PLAY_ROUND.
# Lottery tickets aren't playing. Covers the chat games and the Activity alike, back to the first game logged.
PLAY_BREAK = 300
PLAY_ROUND = 30


async def last_economy_reset(db: Database, guild_id: int) -> float | None:
    """When this server's economy was last reset: the 'economy_reset' setting, or for resets from before that was
    kept, the newest balance set the reset logged in admin_log. None if it never was."""
    kept = await db.get_setting(guild_id, "economy_reset")
    logged = (await _one(db, """SELECT MAX(ts) AS ts FROM admin_log
                                WHERE guild_id=? AND action='set' AND note='Economy reset'""", (guild_id,))).get("ts")
    times = [t for t in (kept, logged) if t]
    return max(times) if times else None


async def players(db: Database, guild_id: int) -> list[dict]:
    """Every player in the server with their balance, totals, time played, last activity and credits bet per game."""
    users = await _all(db, """SELECT user_id, balance, games_played, wins, losses, total_wagered, total_won,
                                     biggest_win, last_daily FROM users WHERE guild_id=?""", (guild_id,))
    games = await _all(db, f"""SELECT user_id, game, SUM(wagered) AS wagered, big_sub(SUM(payout), SUM(wagered)) AS net,
                                     SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END) AS plays, MAX(ts) AS last
                              FROM game_log WHERE guild_id=? AND {after_stats_reset("game_log")}
                              GROUP BY user_id, game""", (guild_id,))
    seen = await _all(db, """SELECT user_id, MAX(ts) AS last FROM balance_log
                             WHERE guild_id=? AND source IS NULL GROUP BY user_id""", (guild_id,))
    in_play = await _all(db, "SELECT user_id, SUM(amount) AS a FROM escrow WHERE guild_id=? GROUP BY user_id",
                         (guild_id,))
    week_start = time.time() - 7 * 86400
    step = f"CASE WHEN prev IS NULL OR ts - prev > {PLAY_BREAK} THEN {PLAY_ROUND} ELSE ts - prev END"
    # Time played always counts every game: a stats reset (/resetstats, the panel) doesn't reset it.
    played = await _all(db, f"""SELECT user_id, SUM({step}) AS secs,
                                       SUM(CASE WHEN ts >= ? THEN {step} ELSE 0 END) AS week
                                FROM (SELECT user_id, ts, LAG(ts) OVER (PARTITION BY user_id ORDER BY ts) AS prev
                                      FROM game_log WHERE guild_id=? AND wagered>0 AND game != 'lottery')
                                GROUP BY user_id""", (week_start, guild_id))
    play_time = {r["user_id"]: (r["secs"] or 0, r["week"] or 0) for r in played}
    reset = await last_economy_reset(db, guild_id)
    bets = await _all(db, """SELECT user_id, SUM(wagered) AS wagered, SUM(CASE WHEN ts >= ? THEN wagered ELSE 0 END) AS w
                             FROM game_log WHERE guild_id=? GROUP BY user_id""", (reset or 0, guild_id))
    since_reset = {r["user_id"]: r["w"] for r in bets} if reset else None
    # Everything they ever bet, also before a stats reset (which zeroes users.total_wagered but keeps game_log). The
    # bigger of the two, because the oldest games may predate game_log.
    logged = {r["user_id"]: r["wagered"] for r in bets}
    stats_resets = {r["user_id"]: r["ts"] for r in await _all(
        db, "SELECT user_id, ts FROM stats_resets WHERE guild_id=?", (guild_id,))}
    cruxes = await db.cruxes(guild_id)
    hidden = await db.leaderboard_hidden(guild_id)
    excluded = await db.stats_excluded(guild_id)
    mix: dict[int, dict] = {}
    net: dict[int, int] = {}
    last: dict[int, float] = {r["user_id"]: r["last"] for r in seen}
    for g in games:
        uid = g["user_id"]
        if g["wagered"]:
            mix.setdefault(uid, {})[g["game"]] = g["wagered"]
        net[uid] = net.get(uid, 0) + (g["net"] or 0)
        last[uid] = max(last.get(uid) or 0, g["last"] or 0)
    escrow = {r["user_id"]: r["a"] for r in in_play}
    out = []
    for u in users:
        uid = u["user_id"]
        out.append({
            "id": str(uid), "balance": u["balance"], "in_play": escrow.get(uid, 0),
            "games": u["games_played"], "wins": u["wins"], "losses": u["losses"],
            "wagered": u["total_wagered"], "won": u["total_won"], "biggest_win": u["biggest_win"],
            "wagered_since_reset": u["total_wagered"] if since_reset is None else since_reset.get(uid, 0),
            "wagered_all_time": max(to_int(u["total_wagered"]) or 0, to_int(logged.get(uid)) or 0),
            "economy_reset": reset,
            "net": net.get(uid, 0), "last_active": last.get(uid) or (u["last_daily"] or None),
            "played": round(play_time.get(uid, (0, 0))[0]), "played_week": round(play_time.get(uid, (0, 0))[1]),
            "crux_until": cruxes[uid][1] if uid in cruxes else None,
            "crux_started": cruxes[uid][0] if uid in cruxes else None,
            "leaderboard_hidden": uid in hidden,
            "stats_excluded": uid in excluded,
            "stats_reset": stats_resets.get(uid),
            "mix": mix.get(uid, {}),
        })
    return out


async def overview(db: Database, guild_id: int, period: str) -> dict:
    span = PERIODS.get(period, PERIODS["30d"])
    now = time.time()
    since = now - span if span else 0
    played = "guild_id=? AND ts>=? AND wagered>0"
    economy = await _one(db, "SELECT COALESCE(SUM(balance),0) AS held, COUNT(*) AS accounts FROM counted_users WHERE guild_id=?",
                         (guild_id,))
    in_play = await _one(db, "SELECT COALESCE(SUM(amount),0) AS a FROM counted_escrow WHERE guild_id=?", (guild_id,))
    pot = await _one(db, "SELECT COALESCE(SUM(pot),0) AS p FROM lottery WHERE guild_id=?", (guild_id,))
    active = await _one(db, """SELECT COUNT(DISTINCT user_id) AS week,
                                      COUNT(DISTINCT CASE WHEN ts >= ? THEN user_id END) AS day
                               FROM counted_balance_log WHERE guild_id=? AND ts>=? AND source IS NULL""",
                        (now - 86400, guild_id, now - 7 * 86400))
    # one read of the games, per game and player; the totals and the list per game are added up from it
    by_game: dict[str, dict] = {}
    players: set[int] = set()
    for r in await _all(db, """SELECT game, user_id, SUM(CASE WHEN wagered>0 THEN 1 ELSE 0 END) AS plays,
                                      SUM(wagered) AS wagered, SUM(payout) AS paid
                               FROM counted_game_log WHERE guild_id=? AND ts>=? GROUP BY game, user_id""",
                        (guild_id, since)):
        g = by_game.setdefault(r["game"], {"game": r["game"], "plays": 0, "wagered": 0, "paid": 0, "players": 0})
        for k in ("plays", "wagered", "paid"):
            g[k] += r[k]
        g["players"] += 1
        if r["plays"]:
            players.add(r["user_id"])
    games = sorted(by_game.values(), key=lambda g: g["wagered"], reverse=True)
    money = await _all(db, """SELECT kind, COUNT(*) AS n,
                                     COALESCE(SUM(CASE WHEN big_cmp(amount, 0) > 0 THEN amount END), 0) AS added,
                                     COALESCE(big_neg(SUM(CASE WHEN big_cmp(amount, 0) < 0 THEN amount END)), 0) AS removed
                              FROM counted_money_log WHERE guild_id=? AND ts>=? GROUP BY kind""", (guild_id, since))
    # per day: games won / lost / even, credits bet and paid out (local days, oldest first, empty days included)
    days = CHART_DAYS.get(period, 30)
    today = datetime.date.today()
    first = today - datetime.timedelta(days=days - 1)
    start_ts = time.mktime(first.timetuple())
    rows = await _all(db, f"""SELECT date(ts, 'unixepoch', 'localtime') AS day,
                                     SUM(CASE WHEN big_cmp(payout, wagered) > 0 THEN 1 ELSE 0 END) AS won,
                                     SUM(CASE WHEN big_cmp(payout, wagered) < 0 THEN 1 ELSE 0 END) AS lost,
                                     SUM(CASE WHEN big_cmp(payout, wagered) = 0 THEN 1 ELSE 0 END) AS even,
                                     SUM(wagered) AS wagered, SUM(payout) AS paid
                              FROM counted_game_log WHERE {played} GROUP BY day""", (guild_id, start_ts))
    by_day = {r["day"]: r for r in rows}
    daily = []
    for i in range(days):
        d = (first + datetime.timedelta(days=i)).isoformat()
        r = by_day.get(d, {})
        daily.append({"day": d, "won": r.get("won", 0), "lost": r.get("lost", 0), "even": r.get("even", 0),
                      "wagered": r.get("wagered", 0), "paid": r.get("paid", 0)})
    circulation = await db.circulation_history(guild_id, since, buckets=200)
    edits = await _one(db, "SELECT COUNT(*) AS n, COALESCE(SUM(big_sub(after, before)), 0) AS net FROM counted_admin_log "
                           "WHERE guild_id=? AND ts>=?", (guild_id, since))
    return {
        "period": period, "since": since or None,
        "kpis": {
            "held": economy["held"], "in_play": in_play["a"], "accounts": economy["accounts"],
            "active_day": active["day"], "active_week": active["week"],
            "games": sum(g["plays"] for g in games), "wagered": sum(g["wagered"] for g in games),
            "paid": sum(g["paid"] for g in games), "players": len(players), "lottery_pot": pot["p"],
            "edits": edits["n"], "edits_net": edits["net"],
        },
        "games": games, "money": money, "daily": daily,
        "circulation": [[ts, total] for ts, total in circulation],
    }


async def player_detail(db: Database, guild_id: int, user_id: int) -> dict:
    stats = await db.player_stats(guild_id, user_id)
    edits = await _all(db, """SELECT id, action, amount, before, after, note, ts FROM admin_log
                              WHERE guild_id=? AND user_id=? ORDER BY ts DESC LIMIT 20""", (guild_id, user_id))
    return {"stats": stats, "edits": edits}   # balance over time: balance_window


async def balance_window(db: Database, guild_id: int, user_id: int, start: float, end: float,
                         limit: int = 600) -> list[list]:
    """A player's balance from `start` to `end` (unix times; start 0 = from the first record) as [ts, balance]
    points, oldest first. The line starts at `start` with the balance it had then and runs on to `end`. Thinned to
    about `limit` time slots, keeping each slot's lowest and highest balance so peaks and dips survive."""
    before, rows = await db.balance_history(guild_id, user_id, start)
    points = [[r["ts"], r["balance"]] for r in rows if r["ts"] <= end]
    last = points[-1][1] if points else before
    if start and before is not None:
        points.insert(0, [start, before])
    if len(points) > limit * 2:
        t0, t1 = points[0][0], points[-1][0]
        width = (t1 - t0) / limit or 1
        thinned, slot, slot_no = [], [], None
        for p in points:
            n = int((p[0] - t0) / width)
            if slot and n != slot_no:
                lo, hi = min(slot, key=lambda x: x[1]), max(slot, key=lambda x: x[1])
                thinned += sorted({tuple(lo), tuple(hi), tuple(slot[-1])})
                slot = []
            slot_no = n
            slot.append(p)
        if slot:
            lo, hi = min(slot, key=lambda x: x[1]), max(slot, key=lambda x: x[1])
            thinned += sorted({tuple(lo), tuple(hi), tuple(slot[-1])})
        points = [list(p) for p in thinned]
    if last is not None and (not points or points[-1][0] < end):
        points.append([end, last])
    return points


async def reset_preview(db: Database, guild_id: int) -> dict:
    """What an economy reset would do: players, how many of them would change, credits held now and after."""
    start = config.STARTING_BALANCE
    row = await _one(db, """SELECT COUNT(*) AS players, COALESCE(SUM(balance), 0) AS held,
                                   COALESCE(SUM(balance != ?), 0) AS changed FROM users WHERE guild_id=?""",
                     (start, guild_id))
    out = {"players": row["players"], "changed": row["changed"], "starting_balance": start,
           "before": row["held"], "after": start * row["players"], "also": []}
    for h in db.reset_hooks:          # extensions whose per-player state the reset clears too
        out["also"] += await h.reset_preview(guild_id)
    return out


async def edits(db: Database, guild_id: int, limit: int = 50) -> list[dict]:
    rows = await _all(db, """SELECT id, user_id, action, amount, before, after, note, ts FROM admin_log
                             WHERE guild_id=? ORDER BY ts DESC LIMIT ?""", (guild_id, limit))
    for r in rows:
        r["user_id"] = str(r["user_id"])
    return rows


async def activity(db: Database, guild_id: int, before: tuple[float, str] | None, after: float | None,
                   limit: int = 100) -> list[dict]:
    """Everything that moved credits, newest first: finished games (game_log) and other movements such as daily
    claims, payments, shop purchases and admin changes (money_log). `before` pages back: the time and id of the last
    row shown (a whole group can have the same time, after an economy reset for example). `after` gets what's new.
    balance: what the player had right after it (None when it isn't one player's, or there's no record)."""
    def cond(table: str) -> tuple[str, list]:
        """At the same time, games come before other movements, and higher ids first."""
        sql, params = "", []
        if before is not None:
            ts, last = before
            sql += " AND (ts < ?"
            params.append(ts)
            if last[:1] == table:
                sql += " OR ts = ? AND id < ?"
                params += [ts, int(last[1:])]
            elif last[:1] == "g":         # the last row shown was a game: the other movements of that moment follow
                sql += " OR ts = ?"
                params.append(ts)
            sql += ")"
        if after is not None:
            sql += " AND ts > ?"
            params.append(after)
        return sql, params
    (games, game_params), (moves, move_params) = cond("g"), cond("m")
    sql = f"""SELECT * FROM (
                  SELECT 'g' || id AS id, 0 AS late, id AS n, ts, user_id, 'game' AS type, game AS kind, wagered, payout,
                         big_sub(payout, wagered) AS delta, NULL AS other_id
                  FROM game_log WHERE guild_id=? {games}
                  UNION ALL
                  SELECT 'm' || id, 1, id, ts, user_id, 'money', kind, NULL, NULL,
                         CASE WHEN kind='pay' THEN big_neg(amount) ELSE amount END, other_id
                  FROM money_log WHERE guild_id=? {moves}
              ) ORDER BY ts DESC, late, n DESC LIMIT ?"""
    # The balance is logged just before the game is, but with rounded times and sometimes a moment later.
    sql = f"""SELECT x.*, (SELECT b.balance FROM balance_log b
                           WHERE b.guild_id=? AND b.user_id=x.user_id AND b.ts <= x.ts + {BALANCE_SLACK}
                           ORDER BY b.ts DESC, b.id DESC LIMIT 1) AS balance
              FROM ({sql}) x ORDER BY x.ts DESC, x.late, x.n DESC"""
    rows = await _all(db, sql, (guild_id, guild_id, *game_params, guild_id, *move_params, limit))
    for r in rows:
        del r["late"], r["n"]
        r["user_id"] = str(r["user_id"]) if r["user_id"] is not None else None
        r["other_id"] = str(r["other_id"]) if r["other_id"] is not None else None
    return rows
