"""
Universal Music Link Resolver v4.4 (utils/universal_links.py)

Supports virtually every music platform in the world with zero API keys:
  - Amazon Music (User Playlists, Playlists, Albums & Single Tracks via /embed/ + curl_cffi)
  - Apple Music (Tracks, Full Albums via iTunes API & Playlists via JSON-LD)
  - Deezer (Tracks, Albums & 100-song Playlists via official public API)
  - JioSaavn, Gaana, Wynk, Hungama, Tidal, Shazam, Audiomack, Pandora, Napster
  - Short-link expander (spotify.link, spoti.fi, apple.co, deezer.page.link, amzn.to, on.soundcloud.com)
  - Odesli / Songlink ISRC Engine (with fast 2.5s timeout fallback)
"""

import os
import re
import json
import html
import time
import urllib.parse
from html.parser import HTMLParser
from typing import Optional
import aiohttp

try:
    from curl_cffi.requests import AsyncSession as CurlAsyncSession
except ImportError:
    CurlAsyncSession = None

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

_ODESLI_API = "https://api.song.link/v1-alpha.1/links"
_DEEZER_API = "https://api.deezer.com"
_ITUNES_API = "https://itunes.apple.com/lookup"

_SHORTLINK_DOMAINS = (
    "spotify.link", "spoti.fi", "link.tospotify.com",
    "deezer.page.link", "dzr.page.link",
    "apple.co", "amzn.to",
    "on.soundcloud.com", "snd.sc",
    "song.link", "odesli.co", "album.link",
    "bit.ly", "tinyurl.com", "t.co",
    "open.wynk.in", "shz.am",
)

_YTDLP_NATIVE_DOMAINS = (
    "youtube.com", "youtu.be", "music.youtube.com",
    "soundcloud.com", "bandcamp.com", "mixcloud.com",
    "twitch.tv", "vimeo.com", "dailymotion.com", "bilibili.com",
)

_UNIVERSAL_MUSIC_DOMAINS = (
    "music.apple.com", "itunes.apple.com",
    "deezer.com", "tidal.com", "listen.tidal.com",
    "music.amazon.", "jiosaavn.com", "saavn.com",
    "gaana.com", "wynk.in", "hungama.com",
    "pandora.com", "napster.com", "audiomack.com",
    "anghami.com", "boomplay.com", "qobuz.com",
    "music.yandex.", "shazam.com", "song.link", "odesli.co", "album.link",
)

_UNIVERSAL_SESSION: Optional[aiohttp.ClientSession] = None
_LINK_CACHE: dict[str, tuple[float, list[dict]]] = {}
_CACHE_TTL = 3600.0


def _get_session() -> aiohttp.ClientSession:
    global _UNIVERSAL_SESSION
    if _UNIVERSAL_SESSION is None or _UNIVERSAL_SESSION.closed:
        _UNIVERSAL_SESSION = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=30, keepalive_timeout=120.0),
            timeout=aiohttp.ClientTimeout(total=8.0),
            headers=_HEADERS,
        )
    return _UNIVERSAL_SESSION


def is_url(text: str) -> bool:
    t = (text or "").strip().lower()
    return t.startswith(("http://", "https://"))


def is_shortlink(url: str) -> bool:
    low = (url or "").lower()
    return any(d in low for d in _SHORTLINK_DOMAINS)


def is_native_ytdlp_url(url: str) -> bool:
    low = (url or "").lower()
    if any(low.split("?")[0].endswith(ext) for ext in (".mp3", ".flac", ".wav", ".ogg", ".m4a", ".opus", ".aac")):
        return True
    return any(d in low for d in _YTDLP_NATIVE_DOMAINS)


def is_universal_music_url(url: str) -> bool:
    if not is_url(url):
        return False
    low = url.lower()
    if is_native_ytdlp_url(low):
        return False
    return any(d in low for d in _UNIVERSAL_MUSIC_DOMAINS)


def is_yt_playlist_url(url: str) -> bool:
    if not is_url(url):
        return False
    low = url.lower()
    if not any(d in low for d in ("youtube.com", "youtu.be", "music.youtube.com")):
        return False
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    list_id = (qs.get("list") or [""])[0]
    if not list_id or list_id.startswith("RD"):
        return False
    return "/playlist" in parsed.path.lower() or "music.youtube.com" in low or not qs.get("v")


async def expand_url(url: str) -> str:
    if not is_url(url) or not is_shortlink(url):
        return url
    session = _get_session()
    try:
        async with session.get(url, allow_redirects=True, timeout=aiohttp.ClientTimeout(total=5.0)) as resp:
            final_url = str(resp.url)
            if final_url.startswith("http"):
                return final_url
    except Exception:
        pass
    return url


async def _fetch_html_smart(url: str) -> str:
    """Fetch HTML via aiohttp first, falling back to curl_cffi Chrome impersonation on 403/empty."""
    session = _get_session()
    try:
        async with session.get(url, headers=_HEADERS, timeout=aiohttp.ClientTimeout(total=7.0)) as resp:
            if resp.status == 200:
                txt = await resp.text(errors="ignore")
                if len(txt) > 2500:
                    return txt
    except Exception:
        pass

    if CurlAsyncSession is not None:
        try:
            async with CurlAsyncSession(impersonate="chrome", timeout=9) as cs:
                r = await cs.get(url, allow_redirects=True)
                if r.status_code == 200:
                    return r.text
        except Exception:
            pass
    return ""


class _AmazonEmbedParser(HTMLParser):
    """Parse track titles, artists, ASINs, and artwork from Amazon Music /embed/ HTML."""

    def __init__(self):
        super().__init__()
        self.tracks: list[dict] = []
        self.cover_art: str = ""
        self._in_title_div = False
        self._in_artist_div = False
        self._in_title_a = False
        self._in_artist_a = False
        self._cur_title: list[str] = []
        self._cur_artist: list[str] = []
        self._cur_asin: str = ""
        self._cur_href: str = ""

    def handle_starttag(self, tag, attrs):
        amap = dict(attrs)
        cls = amap.get("class") or ""

        if tag == "img" and not self.cover_art:
            src = amap.get("src") or ""
            if "media-amazon.com/images" in src and ("album" in cls.lower() or "art" in cls.lower() or "cover" in cls.lower() or "image" in cls.lower()):
                self.cover_art = src

        if tag == "div":
            if "trackListTitle" in cls or "trackTitle" in cls:
                self._in_title_div = True
                self._cur_title = []
                self._cur_asin = ""
                self._cur_href = ""
            elif "trackListArtist" in cls or "trackArtist" in cls:
                self._in_artist_div = True
                self._cur_artist = []
        elif tag == "a":
            if self._in_title_div:
                self._in_title_a = True
                href = html.unescape(amap.get("href") or "")
                self._cur_href = href
                m_asin = re.search(r"trackAsin=([A-Z0-9]{10})", href, re.I)
                if m_asin:
                    self._cur_asin = m_asin.group(1)
            elif self._in_artist_div:
                self._in_artist_a = True

    def handle_endtag(self, tag):
        if tag == "a":
            self._in_title_a = False
            self._in_artist_a = False
        elif tag == "div":
            if self._in_title_div:
                self._in_title_div = False
            elif self._in_artist_div:
                self._in_artist_div = False
                title = html.unescape("".join(self._cur_title)).strip()
                artist = html.unescape("".join(self._cur_artist)).strip()
                if title:
                    self.tracks.append({
                        "title": title,
                        "artist": artist or "Unknown Artist",
                        "asin": self._cur_asin,
                        "href": self._cur_href,
                    })
                self._cur_title = []
                self._cur_artist = []

    def handle_data(self, data):
        if self._in_title_a or (self._in_title_div and not self._cur_title):
            if data.strip():
                self._cur_title.append(data)
        elif self._in_artist_a or (self._in_artist_div and not self._cur_artist):
            if data.strip():
                self._cur_artist.append(data)


async def _resolve_amazon_music(url: str) -> list[dict]:
    """Resolve Amazon Music user-playlists, playlists, albums & tracks via /embed/{id}."""
    max_tracks = int(os.environ.get("MAX_QUEUE_SIZE", 100))
    parsed = urllib.parse.urlparse(url)
    host = parsed.netloc or "music.amazon.in"
    qs = urllib.parse.parse_qs(parsed.query)
    wanted_asin = (qs.get("trackAsin") or [""])[0].strip()

    # Extract entity ID from /user-playlists/{id}, /playlists/{id}, /albums/{id}, /tracks/{id}, /embed/{id}
    m = re.search(
        r"/(?:user-playlists|playlists|albums|tracks|embed)/([A-Za-z0-9_-]+)",
        parsed.path,
        re.IGNORECASE,
    )
    if not m:
        return []

    entity_id = m.group(1)
    # If user shared an album URL with ?trackAsin=..., fetch embed for that specific track or filter album
    embed_url = f"https://{host}/embed/{entity_id}"

    page_html = ""
    if CurlAsyncSession is not None:
        try:
            async with CurlAsyncSession(impersonate="chrome", timeout=10) as cs:
                r = await cs.get(embed_url, allow_redirects=True)
                if r.status_code == 200:
                    page_html = r.text
        except Exception:
            pass
    if not page_html:
        page_html = await _fetch_html_smart(embed_url)
    if not page_html:
        return []

    parser = _AmazonEmbedParser()
    parser.feed(page_html)

    # Grab fallback album/playlist artwork if parser didn't catch img class
    cover = parser.cover_art
    if not cover:
        m_img = re.search(r'https://m\.media-amazon\.com/images/I/[A-Za-z0-9_+%-]+\.(?:jpg|jpeg|png|webp)', page_html)
        if m_img:
            cover = m_img.group(0)

    raw_tracks = parser.tracks
    if wanted_asin and raw_tracks:
        filtered = [t for t in raw_tracks if t.get("asin", "").upper() == wanted_asin.upper()]
        if filtered:
            raw_tracks = filtered

    results: list[dict] = []
    for t in raw_tracks[:max_tracks]:
        results.append({
            "title": t["title"],
            "artist": t["artist"],
            "duration_ms": 0,
            "thumbnail": cover,
            "url": url,
            "direct_yt_url": "",
        })
    return results


async def resolve_odesli_track(url: str) -> Optional[dict]:
    session = _get_session()
    try:
        ep = f"{_ODESLI_API}?url={urllib.parse.quote(url, safe='')}&userCountry=IN"
        async with session.get(
            ep,
            headers={**_HEADERS, "Accept": "application/json"},
            timeout=aiohttp.ClientTimeout(total=2.5),
        ) as resp:
            if resp.status != 200:
                return None
            data = await resp.json()

        links = data.get("linksByPlatform") or {}
        entities = data.get("entitiesByUniqueId") or {}
        ytm_link = (links.get("youtubeMusic") or {}).get("url", "")
        yt_link = (links.get("youtube") or {}).get("url", "")
        sc_link = (links.get("soundcloud") or {}).get("url", "")
        direct_url = ytm_link or yt_link or sc_link

        entity_uid = data.get("entityUniqueId", "")
        meta = entities.get(entity_uid) or {}
        for uid, ent in entities.items():
            if uid.startswith(("SPOTIFY_SONG", "ITUNES_SONG", "DEEZER_SONG")):
                if ent.get("title") and ent.get("artistName"):
                    meta = ent
                    break

        title = (meta.get("title") or "").strip()
        artist = (meta.get("artistName") or "").strip()
        thumb = meta.get("thumbnailUrl") or ""

        if not title and not direct_url:
            return None

        if direct_url and "music.youtube.com/watch" in direct_url:
            direct_url = direct_url.replace("music.youtube.com/watch", "www.youtube.com/watch")

        return {
            "title": title or "Unknown Title",
            "artist": artist or "Unknown Artist",
            "duration_ms": 0,
            "thumbnail": thumb,
            "url": url,
            "direct_yt_url": direct_url,
        }
    except Exception:
        return None


async def _resolve_deezer(url: str) -> list[dict]:
    m = re.search(r"deezer\.com/(?:[a-z]{2}/)?(track|album|playlist)/(\d+)", url, re.IGNORECASE)
    if not m:
        return []
    kind, obj_id = m.group(1).lower(), m.group(2)
    max_tracks = int(os.environ.get("MAX_QUEUE_SIZE", 100))
    session = _get_session()

    try:
        async with session.get(f"{_DEEZER_API}/{kind}/{obj_id}") as resp:
            if resp.status != 200:
                return []
            data = await resp.json()
        if "error" in data:
            return []

        if kind == "track":
            odesli = await resolve_odesli_track(url)
            return [{
                "title": data.get("title", ""),
                "artist": (data.get("artist") or {}).get("name", "Unknown Artist"),
                "duration_ms": int(data.get("duration") or 0) * 1000,
                "thumbnail": (data.get("album") or {}).get("cover_big", ""),
                "url": data.get("link") or url,
                "direct_yt_url": (odesli or {}).get("direct_yt_url", ""),
            }]

        items = (data.get("tracks") or {}).get("data") or []
        album_cover = data.get("cover_big") or data.get("picture_big") or ""
        results = []
        for it in items[:max_tracks]:
            t_title = (it.get("title") or "").strip()
            if not t_title:
                continue
            results.append({
                "title": t_title,
                "artist": (it.get("artist") or {}).get("name", "Unknown Artist"),
                "duration_ms": int(it.get("duration") or 0) * 1000,
                "thumbnail": (it.get("album") or {}).get("cover_big") or album_cover,
                "url": it.get("link") or url,
                "direct_yt_url": "",
            })
        return results
    except Exception:
        return []


def _parse_iso_duration_ms(iso_str: str) -> int:
    if not iso_str or not isinstance(iso_str, str):
        return 0
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?", iso_str.upper())
    if not m:
        return 0
    h = int(m.group(1) or 0)
    mins = int(m.group(2) or 0)
    secs = float(m.group(3) or 0)
    return int((h * 3600 + mins * 60 + secs) * 1000)


async def _resolve_apple_music(url: str) -> list[dict]:
    max_tracks = int(os.environ.get("MAX_QUEUE_SIZE", 100))
    parsed = urllib.parse.urlparse(url)
    qs = urllib.parse.parse_qs(parsed.query)
    song_id_param = (qs.get("i") or [""])[0]

    if song_id_param or "/song/" in parsed.path.lower():
        odesli = await resolve_odesli_track(url)
        if odesli and (odesli.get("direct_yt_url") or odesli.get("title")):
            return [odesli]
        m_sid = re.search(r"/(\d+)(?:\?|$)", url)
        sid = song_id_param or (m_sid.group(1) if m_sid else "")
        if sid:
            session = _get_session()
            try:
                async with session.get(f"{_ITUNES_API}?id={sid}&entity=song") as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        for r in data.get("results", []):
                            if r.get("wrapperType") == "track" and r.get("trackName"):
                                return [{
                                    "title": r["trackName"],
                                    "artist": r.get("artistName", "Unknown Artist"),
                                    "duration_ms": int(r.get("trackTimeMillis") or 0),
                                    "thumbnail": (r.get("artworkUrl100") or "").replace("100x100", "600x600"),
                                    "url": r.get("trackViewUrl") or url,
                                    "direct_yt_url": "",
                                }]
            except Exception:
                pass

    if "/album/" in parsed.path.lower():
        m_id = re.search(r"/(\d+)(?:\?|$)", url)
        if m_id:
            session = _get_session()
            try:
                async with session.get(f"{_ITUNES_API}?id={m_id.group(1)}&entity=song") as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        tracks = []
                        for r in data.get("results", []):
                            if r.get("wrapperType") == "track" and r.get("trackName"):
                                tracks.append({
                                    "title": r["trackName"],
                                    "artist": r.get("artistName", "Unknown Artist"),
                                    "duration_ms": int(r.get("trackTimeMillis") or 0),
                                    "thumbnail": (r.get("artworkUrl100") or "").replace("100x100", "600x600"),
                                    "url": r.get("trackViewUrl") or url,
                                    "direct_yt_url": "",
                                })
                        if tracks:
                            return tracks[:max_tracks]
            except Exception:
                pass

    return await _resolve_generic_html(url)


async def _resolve_generic_html(url: str) -> list[dict]:
    max_tracks = int(os.environ.get("MAX_QUEUE_SIZE", 100))
    page_html = await _fetch_html_smart(url)
    if not page_html:
        return []

    og_img = ""
    m_img = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
    if not m_img:
        m_img = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', page_html, re.I)
    if m_img:
        og_img = html.unescape(m_img.group(1)).strip()

    ld_blocks = re.findall(
        r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        page_html,
        re.DOTALL | re.IGNORECASE,
    )
    results: list[dict] = []
    for raw_ld in ld_blocks:
        try:
            obj = json.loads(raw_ld.strip())
        except Exception:
            continue
        objs = obj if isinstance(obj, list) else [obj]
        for node in objs:
            if not isinstance(node, dict):
                continue
            ntype = str(node.get("@type") or "").lower()

            track_arr = node.get("track")
            if isinstance(track_arr, dict):
                track_arr = track_arr.get("itemListElement") or [track_arr]
            if isinstance(track_arr, list) and track_arr:
                default_artist = ""
                by_a = node.get("byArtist") or node.get("author")
                if isinstance(by_a, dict):
                    default_artist = by_a.get("name", "")
                elif isinstance(by_a, list) and by_a and isinstance(by_a[0], dict):
                    default_artist = by_a[0].get("name", "")

                for item in track_arr[:max_tracks]:
                    if not isinstance(item, dict):
                        continue
                    rec = item.get("item") if isinstance(item.get("item"), dict) else item
                    t_name = html.unescape(str(rec.get("name") or "")).strip()
                    if not t_name:
                        continue
                    t_art = default_artist
                    ba = rec.get("byArtist")
                    if isinstance(ba, dict) and ba.get("name"):
                        t_art = ba["name"]
                    elif isinstance(ba, list) and ba and isinstance(ba[0], dict):
                        t_art = ba[0].get("name", default_artist)
                    results.append({
                        "title": t_name,
                        "artist": html.unescape(str(t_art or "")).strip() or "Unknown Artist",
                        "duration_ms": _parse_iso_duration_ms(rec.get("duration", "")),
                        "thumbnail": og_img,
                        "url": rec.get("url") or url,
                        "direct_yt_url": "",
                    })
                if results:
                    return results

            if "musicrecording" in ntype and node.get("name"):
                t_name = html.unescape(str(node["name"])).strip()
                t_art = ""
                ba = node.get("byArtist")
                if isinstance(ba, dict):
                    t_art = ba.get("name", "")
                elif isinstance(ba, list) and ba and isinstance(ba[0], dict):
                    t_art = ba[0].get("name", "")
                return [{
                    "title": t_name,
                    "artist": html.unescape(str(t_art or "")).strip() or "Unknown Artist",
                    "duration_ms": _parse_iso_duration_ms(node.get("duration", "")),
                    "thumbnail": og_img,
                    "url": url,
                    "direct_yt_url": "",
                }]

    m_title = re.search(r'<meta[^>]+property=["\']og:title["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
    if not m_title:
        m_title = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:title["\']', page_html, re.I)
    if not m_title:
        m_title = re.search(r"<title[^>]*>(.*?)</title>", page_html, re.I | re.DOTALL)

    if m_title:
        raw_t = html.unescape(m_title.group(1)).strip()
        clean_t = re.sub(
            r"\s*(?:\||-|–|—|on)\s*(?:JioSaavn|Saavn|Gaana(?:\.com)?|Wynk(?:\s*Music)?|"
            r"Apple\s*Music|Amazon\s*Music|TIDAL|Deezer|Shazam|Hungama|Qobuz|Pandora|"
            r"Audiomack|Anghami|Boomplay|Listen\s+Online|MP3\s+Song).*$",
            "",
            raw_t,
            flags=re.IGNORECASE,
        ).strip()
        clean_t = re.sub(r"\s*\(Full\s*Song.*?\)", "", clean_t, flags=re.I).strip()

        artist = ""
        m_desc = re.search(r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)["\']', page_html, re.I)
        if m_desc:
            desc = html.unescape(m_desc.group(1))
            m_by = re.search(r"\bby\s+([^•|\.,\n]+)", desc, re.I)
            if m_by:
                artist = m_by.group(1).strip()

        if not artist:
            for sep in (" - ", " by ", " – ", " — "):
                if sep in clean_t:
                    p1, p2 = [p.strip() for p in clean_t.split(sep, 1)]
                    clean_t, artist = p1, p2
                    break

        if clean_t and len(clean_t) >= 2 and clean_t.lower() not in ("amazon music", "apple music", "jiosaavn", "gaana"):
            return [{
                "title": clean_t,
                "artist": artist or "Unknown Artist",
                "duration_ms": 0,
                "thumbnail": og_img,
                "url": url,
                "direct_yt_url": "",
            }]

    return []


async def resolve_universal_link(url: str) -> list[dict]:
    """Master entry point for Amazon Music, Apple Music, Deezer, JioSaavn, Gaana, Wynk, Tidal, etc."""
    cache_key = url.strip()
    cached = _LINK_CACHE.get(cache_key)
    if cached and (time.time() - cached[0] < _CACHE_TTL):
        return [dict(x) for x in cached[1]]

    low = url.lower()
    results: list[dict] = []

    if "music.amazon." in low:
        results = await _resolve_amazon_music(url)
    elif "deezer.com" in low:
        results = await _resolve_deezer(url)
    elif "music.apple.com" in low or "itunes.apple.com" in low:
        results = await _resolve_apple_music(url)
    else:
        if not any(k in low for k in ("/playlist", "/album", "/featured", "/user-playlists")):
            odesli = await resolve_odesli_track(url)
            if odesli and (odesli.get("direct_yt_url") or odesli.get("title")):
                results = [odesli]
        if not results:
            results = await _resolve_generic_html(url)

    if results:
        if len(_LINK_CACHE) > 250:
            now_t = time.time()
            for k in [k for k, v in _LINK_CACHE.items() if now_t - v[0] >= _CACHE_TTL]:
                _LINK_CACHE.pop(k, None)
            if len(_LINK_CACHE) > 250:
                _LINK_CACHE.clear()
        _LINK_CACHE[cache_key] = (time.time(), results)
    return results


async def close_universal_session():
    global _UNIVERSAL_SESSION
    if _UNIVERSAL_SESSION and not _UNIVERSAL_SESSION.closed:
        await _UNIVERSAL_SESSION.close()
    _UNIVERSAL_SESSION = None
