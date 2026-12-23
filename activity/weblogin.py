"""The casino on a website (WEB_LOGIN_URL in .env) as well as inside Discord: "Log in with Discord".

Routes (only while WEB_LOGIN_URL is set)
  GET  /login             sends the browser to Discord's login (OAuth2 with state and PKCE)
  GET  /auth/callback     Discord sends the player back here: the code becomes their account, a 7-day login cookie is
                          set, and they're back on the game menu
  POST /api/web/session   login cookie -> a game session (the same kind the Activity gets) plus the servers they can
                          play in
  POST /api/web/logout    ends the login

Which server
  A server only shows up, and only lets website players in, once its admins turn it on with /config website. The
  page asks for a "web-<server id>" table, and ActivityServer.session_guild() / admit() check on EVERY connection that
  the server has it switched on and that the bot sees the player in it. Nothing the browser says is taken on trust,
  so leaving or being kicked from a server ends website play there straight away. Activity sessions can't use
  website tables, and website sessions can't use Discord's Activity instances.

The login
  - The cookie is __Host- (this site only), HttpOnly (page scripts can't read it), Secure (HTTPS only) and
    SameSite=Strict: no other site can make the browser send it, not even by showing the casino in a frame.
  - Requests that use the cookie must also come from WEB_LOGIN_URL itself (Origin check).
  - Only a SHA-256 hash of the cookie is stored (database.web_logins), so a copy of the database can't log anyone in.
  - `state`, tied to the browser by a short-lived cookie, stops someone slipping their own login into your browser;
    PKCE ties Discord's code to the login that asked for it. The return address is fixed by WEB_LOGIN_URL, never
    taken from the request.
  - Only the `identify` scope is asked for, and Discord's access token is revoked right after reading the account.
  - Logins are rate limited like Activity sign-ins.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import re
import secrets
import time
from typing import TYPE_CHECKING, Awaitable, Callable
from urllib.parse import urlencode, urlsplit

import aiohttp
from aiohttp import web

if TYPE_CHECKING:
    from activity.server import ActivityServer

log = logging.getLogger("jaxcasino.weblogin")

WEB_SETTING = "web_login"          # per-server setting (database settings table): website play switched on
WEB_INSTANCE = re.compile(r"web-([1-9][0-9]{5,21})")   # the table a website player asks for: web-<server id>
LOGIN_COOKIE = "__Host-jc_login"
STATE_COOKIE = "__Host-jc_state"
LOGIN_TTL = 7 * 24 * 60 * 60
STATE_TTL = 10 * 60                # time to finish logging in at Discord
LOGIN_STARTS_PER_ADDRESS = 20      # per minute
MAX_PENDING = 5000                 # logins started and not finished yet

ListGuilds = Callable[[int], Awaitable[list[dict]]]


def web_instance(guild_id: int) -> str:
    return f"web-{guild_id}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def redirect(location: str) -> web.Response:
    return web.Response(status=302, headers={"Location": location, "Cache-Control": "no-store"})


class WebLogin:
    def __init__(self, server: "ActivityServer", base_url: str, list_guilds: ListGuilds,
                 discord: str = "https://discord.com"):
        self.server = server
        parts = urlsplit(base_url)
        self.origin = f"{parts.scheme}://{parts.netloc}"
        self.redirect_uri = base_url.rstrip("/") + "/auth/callback"
        self.list_guilds = list_guilds
        self.discord = discord.rstrip("/")             # tests point this at a stand-in for Discord
        self.api = self.discord + "/api/v10"
        self.pending: dict[str, tuple[str, float]] = {}    # state -> (PKCE verifier, expiry)
        self.game_sessions: dict[str, str] = {}             # login hash -> its game session (reused while valid)

    def routes(self) -> list:
        return [web.get("/login", self.login), web.get("/auth/callback", self.callback),
                web.post("/api/web/session", self.session), web.post("/api/web/logout", self.logout)]

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def set_cookie(resp: web.StreamResponse, name: str, value: str, max_age: int, samesite: str) -> None:
        resp.set_cookie(name, value, max_age=max_age, path="/", secure=True, httponly=True, samesite=samesite)

    def back(self, problem: str | None = None) -> web.Response:
        """To the game menu, with a short code for the menu to explain what went wrong (never personal data)."""
        resp = redirect("/" + (f"?login_error={problem}" if problem else ""))
        self.set_cookie(resp, STATE_COOKIE, "", 0, "Lax")
        return resp

    def origin_ok(self, request: web.Request) -> bool:
        return request.headers.get("Origin", "") == self.origin

    async def login_of(self, request: web.Request) -> tuple[str, int, str] | None:
        """(cookie hash, user id, name) of the request's website login, or None."""
        token = request.cookies.get(LOGIN_COOKIE, "")
        if not token or len(token) > 200:
            return None
        h = hash_token(token)
        found = await self.server.db.web_login_get(h)
        return (h, *found) if found else None

    # ------------------------------------------------------------------ routes
    async def login(self, request: web.Request) -> web.Response:
        if not self.server.rate_ok(request, "login", LOGIN_STARTS_PER_ADDRESS, 600):
            return self.back("busy")
        client_id = self.server.client_id()
        if not client_id or not self.server.client_secret:
            log.error("Website login: the bot's client id or DISCORD_CLIENT_SECRET is missing")
            return self.back("setup")
        now = time.time()
        if len(self.pending) >= MAX_PENDING:
            self.pending = {k: v for k, v in self.pending.items() if v[1] > now}
            if len(self.pending) >= MAX_PENDING:
                return self.back("busy")
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        self.pending[state] = (verifier, now + STATE_TTL)
        query = urlencode({"client_id": str(client_id), "response_type": "code", "redirect_uri": self.redirect_uri,
                           "scope": "identify", "state": state, "code_challenge": challenge,
                           "code_challenge_method": "S256"})
        resp = redirect(f"{self.discord}/oauth2/authorize?{query}")
        # Lax, not Strict: this cookie has to come along when Discord sends the browser back to /auth/callback
        self.set_cookie(resp, STATE_COOKIE, state, STATE_TTL, "Lax")
        return resp

    async def callback(self, request: web.Request) -> web.Response:
        q = request.query
        state = q.get("state", "")
        entry = self.pending.pop(state, None) if state else None
        browser_state = request.cookies.get(STATE_COOKIE, "")
        if (entry is None or entry[1] < time.time() or not browser_state
                or not secrets.compare_digest(state.encode(), browser_state.encode())):
            return self.back("expired")
        code = q.get("code", "")
        if q.get("error") or not code or len(code) > 200:
            return self.back("denied")
        if not self.server.sign_in_allowed(request):
            return self.back("busy")
        client_id, secret = str(self.server.client_id() or ""), self.server.client_secret
        form = {"client_id": client_id, "client_secret": secret, "grant_type": "authorization_code", "code": code,
                "redirect_uri": self.redirect_uri, "code_verifier": entry[0]}
        http = self.server.http
        try:
            async with http.post(f"{self.api}/oauth2/token", data=form) as r:
                token = await r.json(content_type=None)
                if r.status != 200 or not isinstance(token, dict) or "access_token" not in token:
                    log.warning("Website login: code exchange failed (%s): %s", r.status,
                                {k: v for k, v in (token if isinstance(token, dict) else {}).items()
                                 if k in ("error", "error_description")})
                    return self.back("failed")
            access = str(token["access_token"])
            try:
                async with http.get(f"{self.api}/users/@me", headers={"Authorization": f"Bearer {access}"}) as r:
                    if r.status != 200:
                        return self.back("failed")
                    user = await r.json()
                uid, name = int(user["id"]), str(user.get("global_name") or user["username"])[:32]
            finally:
                asyncio.ensure_future(self.revoke(access, client_id, secret))
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, KeyError, TypeError) as e:
            log.warning("Website login: Discord gave no usable answer: %r", e)
            return self.back("failed")
        login = secrets.token_urlsafe(32)
        await self.server.db.web_login_add(hash_token(login), uid, name, time.time() + LOGIN_TTL)
        log.info("Website login: user %s", uid)
        resp = self.back()
        self.set_cookie(resp, LOGIN_COOKIE, login, LOGIN_TTL, "Strict")
        return resp

    async def revoke(self, access: str, client_id: str, secret: str) -> None:
        """We only needed the account's id and name: Discord's token is cancelled straight away."""
        try:
            async with self.server.http.post(f"{self.api}/oauth2/token/revoke", data={
                    "token": access, "token_type_hint": "access_token", "client_id": client_id,
                    "client_secret": secret}) as r:
                await r.read()
        except Exception:
            pass

    async def session(self, request: web.Request) -> web.Response:
        if not self.origin_ok(request):
            return web.json_response({"error": "wrong site"}, status=403)
        login = await self.login_of(request)
        if login is None:
            resp = web.json_response({"login": False}, status=401)
            if LOGIN_COOKIE in request.cookies:
                self.set_cookie(resp, LOGIN_COOKIE, "", 0, "Strict")
            return resp
        h, uid, name = login
        sessions = self.server.sessions
        token = self.game_sessions.get(h)
        s = sessions.get(token) if token else None
        if s is None or not s.web or s.expires < time.time() + 300:
            token = self.server.new_session(uid, name, web=True)
            self.game_sessions[h] = token
            if len(self.game_sessions) > 5000:
                self.game_sessions = {k: v for k, v in self.game_sessions.items() if v in sessions}
        servers = await self.list_guilds(uid)
        return web.json_response({"session": token, "user": {"id": str(uid), "name": name}, "servers": servers})

    async def logout(self, request: web.Request) -> web.Response:
        if not self.origin_ok(request):
            return web.json_response({"error": "wrong site"}, status=403)
        login = await self.login_of(request)
        if login is not None:
            await self.server.db.web_login_delete(login[0])
            session = self.server.sessions.pop(self.game_sessions.pop(login[0], ""), None)
            if session is not None:      # games still open in another tab
                await self.server.close_games("You logged out, so your session ended.", session=session)
        resp = web.json_response({"ok": True})
        self.set_cookie(resp, LOGIN_COOKIE, "", 0, "Strict")
        return resp
