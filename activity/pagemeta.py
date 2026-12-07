"""Link previews for the casino's pages: what Discord (and other apps) show when someone pastes a link.

The server adds these tags to each page as it sends it (ActivityServer.html_page), because a preview picture needs
the site's full address (https://.../static/preview.png), which comes from WEB_LOGIN_URL in .env. Without it, the
tags go out without the picture and the link. Each page's own <title> ("Blackjack · JaxCasino") is the preview title.

The page's own scripts and stylesheets get a version in their address too (/static/blackjack.js?v=<its mtime>): Discord's
proxy and the tunnel in front of the casino can keep an old copy of a file whatever its Cache-Control says, so a changed
file must get a new address to reach the players.
"""
from __future__ import annotations

import html
import re
from pathlib import Path

SITE_NAME = "JaxCasino"
DESCRIPTION = "One more spin never hurt anybody. Slots, poker and live blackjack."
PREVIEW = "/static/preview.png"   # 1200 x 630
TITLE = re.compile(r"<title>(.*?)</title>", re.S)
ASSET = re.compile(r'(\b(?:src|href)=")(/static/[^"?#]+\.(?:js|css))(")')


def add_meta(page: str, path: str, base_url: str, preview_version: int = 0) -> str:
    """The page with its link-preview tags added at the end of <head>."""
    found = TITLE.search(page)
    title = html.unescape(found.group(1).strip()) if found else SITE_NAME
    tags = {"description": DESCRIPTION, "og:type": "website", "og:site_name": SITE_NAME, "og:title": title,
            "og:description": DESCRIPTION, "twitter:card": "summary_large_image"}
    if base_url:
        tags["og:url"] = base_url + path
        tags["og:image"] = f"{base_url}{PREVIEW}?v={preview_version}"   # a new picture gets a new address
        tags["og:image:width"], tags["og:image:height"] = "1200", "630"
        tags["og:image:alt"] = SITE_NAME
    lines = []
    for key, value in tags.items():
        attr = "property" if key.startswith("og:") else "name"
        lines.append(f'  <meta {attr}="{key}" content="{html.escape(value, quote=True)}">')
    return page.replace("</head>", "\n".join(lines) + "\n</head>", 1)


class PageCache:
    """Pages with their tags, read again when the file changes (page edits stay live without a restart)."""

    def __init__(self, static: Path, base_url: str):
        self.static = static
        self.base_url = base_url.rstrip("/")
        # file -> (its mtime, preview mtime, page with tags, its scripts and stylesheets, their mtimes, page to send)
        self.pages: dict[str, tuple] = {}

    def stamp(self, asset: str) -> int:
        try:
            return int((self.static / asset.removeprefix("/static/")).stat().st_mtime)
        except OSError:
            return 0

    def get(self, name: str, path: str) -> str:
        file = self.static / name
        mtime = file.stat().st_mtime
        try:
            preview = (self.static / PREVIEW.removeprefix("/static/")).stat().st_mtime
        except OSError:
            preview = 0.0
        cached = self.pages.get(name)
        if cached is None or cached[0] != mtime or cached[1] != preview:
            page = add_meta(file.read_text(encoding="utf-8"), path, self.base_url, int(preview))
            assets = sorted({m.group(2) for m in ASSET.finditer(page)})
            cached = (mtime, preview, page, assets, None, "")
        # every script and stylesheet with its version: a file that changed gets a new address
        stamps = tuple(self.stamp(a) for a in cached[3])
        if cached[4] != stamps:
            marks = dict(zip(cached[3], stamps))
            sent = ASSET.sub(lambda m: f"{m.group(1)}{m.group(2)}?v={marks[m.group(2)]}{m.group(3)}", cached[2])
            cached = (*cached[:4], stamps, sent)
        self.pages[name] = cached
        return cached[5]
