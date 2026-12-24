"""
Audio Source Manager v4.5 — Top-100 Persistent NVMe Vault, Versioned Matcher & Strict Official Scorer

Architecture:
  - L2 Persistent Vault (/home/container/audio_vault): Retains the server's Top 100
    most-played tracks (up to 600 MB cap, LFU+LRU eviction) across restarts. Linux
    kernel page cache serves hot files straight from ECC RAM without touching Docker's
    64 MiB /dev/shm ceiling (which now holds only the 3 KB read-only active_cookies.txt).
  - Versioned Query Index (index.json, MATCHER_VERSION=3): Bumping MATCHER_VERSION
    automatically invalidates stale query->video mappings so wrong tracks never stick.
  - Hardened Official Scorer: Blocks fake VEVO impersonators ("Lord VEVO"), "UnOfficial",
    lyric re-uploads (7clouds, Vibe Music), spinoffs, and compilations.
  - Universal Links + Deezer Popularity-Ranked Primary-Artist Radio + 7-Preset DSP Rack.
"""

import os
import re
import sys
import json
import math
import time
import glob
import shutil
import socket
import tempfile
import asyncio
import threading
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

import aiohttp
import discord
import yt_dlp

from utils.ffmpeg_setup import get_ffmpeg_executable
from uni_music_links import (
    expand_url,
    is_shortlink,
    is_spotify_url,
    is_universal_music_url,
    is_url,
    is_yt_playlist_url,
    parse_spotify_url,
    resolve_odesli_track,
    resolve_spotify_link,
    resolve_universal_link,
)

# Bump this integer whenever search/scoring rules change to auto-invalidate stale mappings!
MATCHER_VERSION = 7

# ── Global IPv4 RAM DNS Cache (Bounded at 512 entries) ────────────────
_ORIG_GETADDRINFO = socket.getaddrinfo
_DNS_RAM_CACHE: dict[tuple, tuple[float, list]] = {}
_DNS_TTL = 3600.0


def _fast_ipv4_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if family == 0 or family == socket.AF_UNSPEC:
        family = socket.AF_INET
    key = (host, port, family, type, proto, flags)
    now = time.time()
    cached = _DNS_RAM_CACHE.get(key)
    if cached and (now - cached[0] < _DNS_TTL):
        return cached[1]
    try:
        res = _ORIG_GETADDRINFO(host, port, family, type, proto, flags)
    except socket.gaierror:
        res = _ORIG_GETADDRINFO(host, port, 0, type, proto, flags)
    if len(_DNS_RAM_CACHE) > 512:
        _DNS_RAM_CACHE.clear()
    _DNS_RAM_CACHE[key] = (now, res)
    return res


socket.getaddrinfo = _fast_ipv4_getaddrinfo

# ── Persistent Top-100 Audio Vault (NVMe + Kernel Page Cache) ─────────
_AUDIO_VAULT_DIR = os.path.join(os.getcwd(), "audio_vault")
os.makedirs(_AUDIO_VAULT_DIR, exist_ok=True)
_VAULT_INDEX_PATH = os.path.join(_AUDIO_VAULT_DIR, "index.json")
_VAULT_MAX_TRACKS = 100
_VAULT_BYTE_CAP = 600 * 1024 * 1024  # 600 MB cap (~0.35% of 171 GB free NVMe)
_MAX_DOWNLOAD_SECONDS = 900          # >15 min or livestreams stream directly
_VAULT_LOCK = threading.Lock()

# Tiny RAM-only dir solely for read-only active_cookies.txt (3 KB)
_RAM_COOKIE_DIR = (
    "/dev/shm/studio_audio_cache"
    if os.path.isdir("/dev/shm") and os.access("/dev/shm", os.W_OK)
    else tempfile.gettempdir()
)
os.makedirs(_RAM_COOKIE_DIR, exist_ok=True)

_COOKIES_FILE = os.path.join(os.getcwd(), "cookies.txt")
_DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)

# ── 7-Preset Studio Mastering DSP Rack ────────────────────────────────
DSP_PRESETS: dict[str, tuple[str, str, float, str]] = {
    "studio": (
        "Studio Master",
        "48kHz Transparent",
        1.0,
        "alimiter=limit=0.95:attack=5:release=50:level=disabled",
    ),
    "bass": (
        "Sub-Bass Boost",
        "+4.5dB 65Hz Warm",
        1.0,
        "volume=-3dB,equalizer=f=65:width_type=h:width=90:g=4.5,alimiter=limit=0.95:attack=5:release=50:level=disabled",
    ),
    "vocal": (
        "Vocal Clarity",
        "Presence + HPF",
        1.0,
        "highpass=f=85,volume=-2dB,equalizer=f=2800:width_type=h:width=1600:g=3,alimiter=limit=0.95:attack=5:release=50:level=disabled",
    ),
    "slowed": (
        "Slowed + Reverb",
        "0.86x + Hall",
        0.86,
        "asetrate=48000*0.86,aresample=48000,aecho=0.8:0.88:55:0.35,alimiter=limit=0.95:attack=5:release=50:level=disabled",
    ),
    "nightcore": (
        "Nightcore",
        "1.20x Speed/Pitch",
        1.20,
        "asetrate=48000*1.20,aresample=48000,alimiter=limit=0.95:attack=5:release=50:level=disabled",
    ),
    "8d": (
        "8D Spatial",
        "Binaural Orbit",
        1.0,
        "apulsator=hz=0.125,alimiter=limit=0.95:attack=5:release=50:level=disabled",
    ),
    "flat": (
        "Pure Flat",
        "Bit-Perfect 48kHz",
        1.0,
        "",
    ),
}


def get_dsp_info(mode: str) -> tuple[str, str, float, str]:
    return DSP_PRESETS.get(mode, DSP_PRESETS["studio"])


def build_ffmpeg_options(dsp_mode: str = "studio") -> str:
    _, _, _, af = get_dsp_info(dsp_mode)
    if af:
        return f'-vn -threads 1 -loglevel error -filter:a "{af}" -ar 48000 -ac 2'
    return "-vn -threads 1 -loglevel error -ar 48000 -ac 2"


YDL_VAULT_DOWNLOAD = {
    "format": "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best[height<=480]/best",
    "outtmpl": os.path.join(_AUDIO_VAULT_DIR, "%(id)s.%(ext)s"),
    "noplaylist": True,
    "quiet": True,
    "no_warnings": True,
    "default_search": "ytsearch1",
    "source_address": "0.0.0.0",
    "socket_timeout": 8,
    "nocheckcertificate": True,
    "geo_bypass": True,
    "cachedir": False,
    "http_chunk_size": 10485760,
    "retries": 3,
    "fragment_retries": 3,
}

YDL_FLAT_SEARCH = {
    **YDL_VAULT_DOWNLOAD,
    "extract_flat": "in_playlist",
    "ignore_no_formats_error": True,
}

_CLUTTER_RE = re.compile(
    r"\(.*?(?:official|lyric(?:al)?|audio|visualizer|music\s*video|full\s*(?:video|song)|hd|4k).*?\)|"
    r"\[.*?(?:official|lyric(?:al)?|audio|visualizer|music\s*video|full\s*(?:video|song)|hd|4k).*?\]|"
    r"// VALORANT.*|- Topic",
    re.IGNORECASE,
)

_TRAILING_MEDIA_RE = re.compile(
    r"\s+(?:(?:new|latest|official|full|original|hd|4k|promo|teaser)\s+)*(?:music\s+)?(?:lyric(?:al)?\s+)?(?:video|audio|song|mv|m/v|new|latest)\s*$",
    re.IGNORECASE,
)

_ARTIST_NOISE_RE = re.compile(
    r"\b(?:music|official|vevo|records|studios?|entertainment|channel|productions?|worldwide|india)\b",
    re.IGNORECASE,
)

_SPINOFF_RE = re.compile(
    r"(?:\b|_)(?:"
    r"inst\.?|instrumental|karaoke|off\s*vocal|less\s*vocal|backing\s*track|"
    r"acoustic|akustik|ac[uú]stico|acoustique|unplugged|stripped|"
    r"lo-?fi|lofi|orchestral|symphonic|reprise|bootleg|mashup|phonk|"
    r"nightcore|slowed|reverb|8d(?:\s*audio)?|bass\s*boosted|sped\s*up|"
    r"fan\s*made|fanmade|reaction|ringtone|1\s*hour|10\s*hours?|acappella|acapella|"
    r"(?:piano|guitar|violin|drum|vocal|female|male|sad|chill)\s*(?:cover|version|ver\.?)|cover\s*by|"
    r"tiktok\s*version|looped|extended\s*mix|chipmunk|tutorial|lesson|chord|"
    r"un-?official|fan\s*video|fan\s*edit|fan\s*mv|concept\s*video|ai\s*cover|parody|tribute"
    r")(?:\b|_|\)|])",
    re.IGNORECASE,
)

_COMPILATION_RE = re.compile(
    r"\b(?:top\s*\d+|jukebox|non\s*stop|mashup|megamix|full\s*album|"
    r"best\s*of|hits?\s*songs?|back\s*to\s*back|collection|medley|mixtape|playlist\s*mix)\b",
    re.IGNORECASE,
)

_LYRIC_REUPLOAD_CHANNELS = (
    "vibe music", "7clouds", "clsq", "clsq music", "clsq lyrics", "unique vibes", "latinhype", "cloudx music",
    "shadow music", "cakes & eclairs", "dopelyrics", "syrebralvibes",
    "taj tracks", "chilltracks", "royal vibes", "lyrics", "lyric",
    "wave music", "aura melodies", "ethereal music", "vibes", "sr music",
    "chill nation", "nightblue", "prox", "polar records", "pizza music",
    "cassiopeia", "cloudkid", "mrrevillz", "galaxy music", "melody",
    "lord vevo", "trendingtracks", "rap world", "vibe7",
)

_YDL_EXECUTOR = ThreadPoolExecutor(max_workers=3, thread_name_prefix="YTDLPWorker")
_CACHE_HITS = 0
_CACHE_MISSES = 0
_EXTRACT_SEMS: dict[int, asyncio.Semaphore] = {}


def _get_extract_sem() -> asyncio.Semaphore:
    loop = asyncio.get_running_loop()
    lid = id(loop)
    if lid not in _EXTRACT_SEMS:
        _EXTRACT_SEMS[lid] = asyncio.Semaphore(max(1, int(os.environ.get("MAX_CONCURRENT_RESOLVES", "4"))))
    return _EXTRACT_SEMS[lid]
_RADIO_SESSION: aiohttp.ClientSession | None = None
_RB_FEAT_CACHE: dict[tuple[str, str], dict | None] = {}
_RB_SEM_MAP: dict[int, asyncio.Semaphore] = {}
_RB_COOLDOWN_UNTIL: float = 0.0
_ARTIST_STOPWORDS = {"the", "a", "an", "and", "of", "dj", "mc", "feat", "ft"}


_YOUTUBE_HOSTS = frozenset({
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be",
})


def _is_youtube_url(url: str) -> bool:
    if not url:
        return False
    parsed = urllib.parse.urlparse(url.strip())
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    return host in _YOUTUBE_HOSTS


def _get_rb_sem() -> asyncio.Semaphore:
    lid = id(asyncio.get_running_loop())
    if lid not in _RB_SEM_MAP:
        _RB_SEM_MAP[lid] = asyncio.Semaphore(2)
    return _RB_SEM_MAP[lid]


def _artist_tokens(name: str) -> set[str]:
    toks = [w for w in re.findall(r"[a-z0-9]+", (name or "").lower()) if len(w) >= 2 and w not in _ARTIST_STOPWORDS]
    return set(toks) if toks else set(re.findall(r"[a-z0-9]+", (name or "").lower()))


def _rb_artist_matches(target_artist: str, candidate_artists: list[dict]) -> bool:
    t_low = re.sub(r"^the\s+", "", (target_artist or "").strip().lower())
    t_toks = _artist_tokens(target_artist)
    if not t_toks:
        return False
    for ca in (candidate_artists or []):
        cn = str((ca or {}).get("name") or "").strip().lower()
        cn_clean = re.sub(r"^the\s+", "", cn)
        if t_low and (cn_clean == t_low or t_low in cn_clean):
            return True
        c_toks = _artist_tokens(cn)
        if t_toks and t_toks.issubset(c_toks):
            return True
    return False


_ARCHIVE_LABEL_RE = re.compile(
    r"(?:legacy\s*recordings|recordingsvevo|recordsvevo|musicvevo|"
    r"rhino|warner\s*(?:music|records)|universal\s*music|atlantic\s*records|"
    r"columbia\s*records|rca\s*records|epic\s*records|capitol\s*records|"
    r"interscope|republic\s*records|polydor|parlophone|def\s*jam|elektra|"
    r"sub\s*pop|arista|island\s*records|virgin\s*records|napalm\s*records|"
    r"nuclear\s*blast|roadrunner\s*records|epitaph\s*records|monstercat)",
    re.IGNORECASE,
)


def _rb_feature_dist(f1: dict, f2: dict) -> float:
    e = abs(float(f1.get("energy") or 0.0) - float(f2.get("energy") or 0.0))
    v = abs(float(f1.get("valence") or 0.0) - float(f2.get("valence") or 0.0))
    d = abs(float(f1.get("danceability") or 0.0) - float(f2.get("danceability") or 0.0))
    ac = abs(float(f1.get("acousticness") or 0.0) - float(f2.get("acousticness") or 0.0))
    ins = abs(float(f1.get("instrumentalness") or 0.0) - float(f2.get("instrumentalness") or 0.0))
    t = abs(float(f1.get("tempo") or 0.0) - float(f2.get("tempo") or 0.0)) / 180.0
    return math.sqrt(2.0 * e * e + 2.0 * v * v + 1.0 * d * d + 1.2 * ac * ac + 1.4 * ins * ins + 1.0 * t * t)


def _get_radio_session() -> aiohttp.ClientSession:
    global _RADIO_SESSION
    if _RADIO_SESSION is None or _RADIO_SESSION.closed:
        conn = aiohttp.TCPConnector(family=socket.AF_INET, keepalive_timeout=120.0, resolver=aiohttp.ThreadedResolver())
        _RADIO_SESSION = aiohttp.ClientSession(connector=conn, headers={'User-Agent': _DEFAULT_UA, 'Accept-Language': 'en-US,en;q=0.9'}, timeout=aiohttp.ClientTimeout(total=6.0))
    return _RADIO_SESSION


async def close_radio_session():
    global _RADIO_SESSION
    if _RADIO_SESSION and not _RADIO_SESSION.closed:
        await _RADIO_SESSION.close()
    _RADIO_SESSION = None


def is_suspicious_artist_or_title(artist: str, title: str = "") -> bool:
    """Detect tracks saved from lyric re-uploaders or unofficial channels."""
    a_l = (artist or "").lower()
    t_l = (title or "").lower()
    if any(k in a_l for k in _LYRIC_REUPLOAD_CHANNELS):
        return True
    if "unofficial" in t_l or "un-official" in t_l:
        return True
    return False


# ── Persistent Vault Index (LFU+LRU + MATCHER_VERSION Auto-Invalidation) ──


def _load_vault_index_unlocked() -> dict:
    try:
        if os.path.isfile(_VAULT_INDEX_PATH):
            with open(_VAULT_INDEX_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                data.setdefault("by_key", {})
                data.setdefault("by_vid", {})
                if data.get("matcher_version") != MATCHER_VERSION:
                    # Scoring logic upgraded -> purge stale search->video mappings automatically!
                    data["by_key"] = {}
                    data["matcher_version"] = MATCHER_VERSION
                return data
    except Exception:
        pass
    return {"matcher_version": MATCHER_VERSION, "by_key": {}, "by_vid": {}}


def _save_vault_index_unlocked(data: dict):
    try:
        os.makedirs(_AUDIO_VAULT_DIR, exist_ok=True)
        tmp = f"{_VAULT_INDEX_PATH}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(tmp, _VAULT_INDEX_PATH)
    except Exception:
        pass


_VAULT_INDEX = _load_vault_index_unlocked()


def _vault_lookup(cache_key: str) -> dict | None:
    """Return cached metadata dict if key matches current MATCHER_VERSION & local file exists."""
    with _VAULT_LOCK:
        entry = _VAULT_INDEX["by_key"].get(cache_key)
        if not entry:
            return None
        s_url = entry.get("stream_url", "")
        if s_url.startswith("/") and not os.path.isfile(s_url):
            _VAULT_INDEX["by_key"].pop(cache_key, None)
            _save_vault_index_unlocked(_VAULT_INDEX)
            return None
        now = int(time.time())
        entry["last_used"] = now
        entry["plays"] = int(entry.get("plays", 1)) + 1
        vid_id = entry.get("vid_id", "")
        if vid_id and vid_id in _VAULT_INDEX["by_vid"]:
            _VAULT_INDEX["by_vid"][vid_id]["last_used"] = now
            _VAULT_INDEX["by_vid"][vid_id]["plays"] = int(
                _VAULT_INDEX["by_vid"][vid_id].get("plays", 1)
            ) + 1
        if s_url and os.path.isfile(s_url):
            try:
                os.utime(s_url, None)
            except OSError:
                pass
        _save_vault_index_unlocked(_VAULT_INDEX)
        return dict(entry)


def _vault_store(cache_key: str, res: dict, vid_id: str = ""):
    """Store resolved track in the Top-100 Vault and run LFU+LRU eviction."""
    with _VAULT_LOCK:
        now = int(time.time())
        s_url = res.get("stream_url", "")
        is_local = bool(s_url and os.path.isfile(s_url))
        if ".m3u8" in s_url and not is_local:
            return
        prev = _VAULT_INDEX["by_key"].get(cache_key) or {}
        plays = int(prev.get("plays", 0)) + 1

        record = dict(res)
        record["vid_id"] = vid_id
        record["plays"] = plays
        record["last_used"] = now
        _VAULT_INDEX["by_key"][cache_key] = record

        if is_local and vid_id:
            try:
                fsize = os.path.getsize(s_url)
            except OSError:
                fsize = 0
            vprev = _VAULT_INDEX["by_vid"].get(vid_id) or {}
            _VAULT_INDEX["by_vid"][vid_id] = {
                "file": os.path.basename(s_url),
                "plays": int(vprev.get("plays", 0)) + 1,
                "last_used": now,
                "size": fsize,
            }

        # Cap query index at 500 keys (evict oldest)
        if len(_VAULT_INDEX["by_key"]) > 500:
            oldest = sorted(
                _VAULT_INDEX["by_key"].items(),
                key=lambda kv: (kv[1].get("plays", 0), kv[1].get("last_used", 0)),
            )[:150]
            for k, _ in oldest:
                _VAULT_INDEX["by_key"].pop(k, None)

        _evict_vault_files_unlocked(protected_path=s_url if is_local else None)
        _save_vault_index_unlocked(_VAULT_INDEX)


def _evict_vault_files_unlocked(protected_path: str | None = None):
    """Keep Top 100 most-played/recent tracks under 600 MB; reap stale .part files."""
    try:
        now = time.time()
        audio_items = []
        total_bytes = 0

        for fname in os.listdir(_AUDIO_VAULT_DIR):
            if fname in ("index.json", "index.json.tmp"):
                continue
            fpath = os.path.join(_AUDIO_VAULT_DIR, fname)
            if not os.path.isfile(fpath):
                continue
            try:
                st = os.stat(fpath)
            except OSError:
                continue

            if fname.endswith(".part"):
                if now - st.st_mtime > 180:
                    try:
                        os.remove(fpath)
                    except OSError:
                        pass
                continue

            vid_id = os.path.splitext(fname)[0]
            meta = _VAULT_INDEX["by_vid"].get(vid_id) or {}
            plays = int(meta.get("plays", 1))
            last_used = float(meta.get("last_used", st.st_mtime))
            total_bytes += st.st_size
            audio_items.append((plays, last_used, st.st_size, vid_id, fpath))

        if len(audio_items) <= _VAULT_MAX_TRACKS and total_bytes <= _VAULT_BYTE_CAP:
            return

        # Evict lowest play count first, tie-breaking by oldest last_used (LFU + LRU)
        audio_items.sort(key=lambda item: (item[0], item[1]))
        count = len(audio_items)
        for _plays, _lu, size, vid_id, fpath in audio_items:
            if count <= _VAULT_MAX_TRACKS and total_bytes <= _VAULT_BYTE_CAP:
                break
            if protected_path and os.path.abspath(fpath) == os.path.abspath(protected_path):
                continue
            try:
                os.remove(fpath)
                total_bytes -= size
                count -= 1
                _VAULT_INDEX["by_vid"].pop(vid_id, None)
                for k in [k for k, v in _VAULT_INDEX["by_key"].items() if v.get("vid_id") == vid_id]:
                    _VAULT_INDEX["by_key"].pop(k, None)
            except OSError:
                pass
    except Exception:
        pass


def invalidate_cached_track(webpage_url: str = "", title: str = "", artist: str = ""):
    """Purge a bad track & its query mappings from the vault (used by /refetch)."""
    vid_m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", webpage_url or "")
    target_vid = vid_m.group(1) if vid_m else ""
    t_low = (title or "").strip().lower()

    with _VAULT_LOCK:
        dead_keys = set()
        dead_vids = set()
        if target_vid:
            dead_vids.add(target_vid)

        for k, v in _VAULT_INDEX["by_key"].items():
            if (target_vid and v.get("vid_id") == target_vid) or (
                webpage_url and v.get("webpage_url") == webpage_url
            ):
                dead_keys.add(k)
                if v.get("vid_id"):
                    dead_vids.add(v["vid_id"])
            elif t_low and len(t_low) >= 4 and t_low in k:
                dead_keys.add(k)
                if v.get("vid_id"):
                    dead_vids.add(v["vid_id"])

        for k in dead_keys:
            _VAULT_INDEX["by_key"].pop(k, None)

        for vid in dead_vids:
            _VAULT_INDEX["by_vid"].pop(vid, None)
            for m in glob.glob(os.path.join(_AUDIO_VAULT_DIR, f"{vid}.*")):
                try:
                    os.remove(m)
                except OSError:
                    pass

        _save_vault_index_unlocked(_VAULT_INDEX)


def _prepare_ram_cookies() -> str | None:
    if not os.path.isfile(_COOKIES_FILE) or os.path.getsize(_COOKIES_FILE) < 50:
        return None
    try:
        with open(_COOKIES_FILE, "r", encoding="utf-8", errors="ignore") as f:
            if "	" not in f.read(4096):
                return None
    except Exception:
        return None
    ram_cookie = os.path.join(_RAM_COOKIE_DIR, "active_cookies.txt")
    try:
        shutil.copyfile(_COOKIES_FILE, ram_cookie)
        return ram_cookie
    except Exception:
        return _COOKIES_FILE



def get_cache_stats() -> dict:
    count = 0
    total_bytes = 0
    try:
        for fname in os.listdir(_AUDIO_VAULT_DIR):
            if fname in ("index.json", "index.json.tmp") or fname.endswith(".part"):
                continue
            fpath = os.path.join(_AUDIO_VAULT_DIR, fname)
            if os.path.isfile(fpath):
                count += 1
                total_bytes += os.path.getsize(fpath)
    except Exception:
        pass
    total_lookups = _CACHE_HITS + _CACHE_MISSES
    hit_rate = (_CACHE_HITS / total_lookups * 100.0) if total_lookups > 0 else 0.0
    return {
        "dir": _AUDIO_VAULT_DIR,
        "tracks": count,
        "max_tracks": _VAULT_MAX_TRACKS,
        "used_mb": total_bytes / (1024 * 1024),
        "cap_mb": _VAULT_BYTE_CAP / (1024 * 1024),
        "hits": _CACHE_HITS,
        "hit_rate": hit_rate,
    }


class StudioPCMVolumeSource(discord.PCMVolumeTransformer):
    def __init__(self, original: discord.FFmpegPCMAudio, volume: float = 1.0, valid: bool = True):
        super().__init__(original, volume=volume)
        self._valid = valid

    async def wait_until_ready(self, timeout: float = 6.0):
        return

    def has_audio(self) -> bool:
        return self._valid


class Track:
    def __init__(
        self,
        title: str,
        artist: str,
        duration: float,
        stream_url: str,
        webpage_url: str,
        source_url: str,
        requester,
        provider: str = "YouTube",
        thumbnail: str = "",
        user_agent: str = "",
    ):
        self.title = title
        self.artist = artist
        self.duration = duration
        self.stream_url = stream_url
        self.webpage_url = webpage_url
        self.source_url = source_url
        self.requester = requester
        self.provider = provider
        self.thumbnail = thumbnail
        self.user_agent = user_agent or _DEFAULT_UA

    def format_duration(self) -> str:
        if not self.duration:
            return "Live"
        total = max(0, int(self.duration))
        minutes, seconds = divmod(total, 60)
        return f"{minutes}:{seconds:02d}"

    def __repr__(self) -> str:
        return f"Track(title={self.title!r}, artist={self.artist!r}, duration={self.duration})"


class AudioSourceManager:
    """Universal resolver + Strict Official Scorer + Top-100 Persistent NVMe Vault."""

    def __init__(self):
        self.ydl_opts = YDL_VAULT_DOWNLOAD.copy()

    async def _extract_info(
        self,
        query: str,
        flat: bool = False,
        download: bool = False,
        playlist_limit: int = 0,
        force_redownload: bool = False,
    ):
        loop = asyncio.get_running_loop()

        def _extract():
            use_flat = flat or os.environ.get('AUDIO_BACKEND', 'native').strip().lower() == 'lavalink'
            opts = YDL_FLAT_SEARCH.copy() if use_flat else YDL_VAULT_DOWNLOAD.copy()
            if playlist_limit > 0:
                opts["noplaylist"] = False
                opts["playlistend"] = playlist_limit
            proxy = os.environ.get("YT_PROXY", "").strip()
            if proxy:
                opts["proxy"] = proxy
            cookie_path = _prepare_ram_cookies()
            if cookie_path:
                opts["cookiefile"] = cookie_path

            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    info = ydl.extract_info(query, download=False)
                    if info is None:
                        return None
                    if flat or playlist_limit > 0 or os.environ.get('AUDIO_BACKEND', 'native').strip().lower() == 'lavalink':
                        return info

                    entries = info.get("entries")
                    entry = entries[0] if (entries is not None and entries) else info
                    if not entry:
                        return None

                    is_live = bool(entry.get("is_live"))
                    dur = entry.get("duration") or 0
                    vid_id = str(entry.get("id") or "")

                    if download and os.environ.get("AUDIO_BACKEND", "native").strip().lower() != "lavalink" and vid_id and not is_live and (0 < dur <= _MAX_DOWNLOAD_SECONDS):
                        existing = [
                            m for m in glob.glob(os.path.join(_AUDIO_VAULT_DIR, f"{vid_id}.*"))
                            if not m.endswith(".part") and os.path.getsize(m) > 1024
                        ]
                        if existing and not force_redownload:
                            os.utime(existing[0], None)
                            entry["_local_ram_path"] = existing[0]
                        else:
                            target_url = entry.get("webpage_url") or entry.get("original_url") or query
                            dl_info = ydl.extract_info(target_url, download=True)
                            if dl_info:
                                dl_entries = dl_info.get("entries")
                                dl_entry = (
                                    dl_entries[0] if (dl_entries is not None and dl_entries) else dl_info
                                )
                                if dl_entry:
                                    entry = dl_entry
                            matches = [
                                m for m in glob.glob(os.path.join(_AUDIO_VAULT_DIR, f"{vid_id}.*"))
                                if not m.endswith(".part") and os.path.getsize(m) > 1024
                            ]
                            if matches:
                                entry["_local_ram_path"] = matches[0]

                    if entries is not None:
                        info["entries"][0] = entry
                        return info
                    return entry
            except Exception as exc:
                print(f"[yt-dlp] Extraction warning for '{query}': {exc}", flush=True)
                return None

        async with _get_extract_sem():
            return await loop.run_in_executor(_YDL_EXECUTOR, _extract)

    @staticmethod
    def _clean_artist_label(raw_artist: str) -> str:
        a = (raw_artist or "").replace(" - Topic", "").split(",")[0].strip()
        if any(
            lbl in a.lower()
            for lbl in ("sony music", "zee music", "t-series", "speed records", "tips", "yrf", "saregama")
        ):
            return a
        stripped = _ARTIST_NOISE_RE.sub("", a)
        stripped = re.sub(r"\s+", " ", stripped).strip(" -|•")
        return stripped if len(stripped) >= 2 else (a or "Unknown Artist")

    @staticmethod
    def _clean_song_title(raw_title: str) -> str:
        t = _CLUTTER_RE.sub("", raw_title or "")
        if " | " in t:
            t = t.split(" | ", 1)[0].strip()
        t = _TRAILING_MEDIA_RE.sub("", t).strip(" -|•")
        t = re.sub(r"\s+", " ", t).strip()
        return t or (raw_title or "Unknown Title")

    @classmethod
    def _parse_title_and_artist(cls, entry: dict) -> tuple[str, str]:
        raw_title = entry.get("title", "Unknown Title")
        raw_channel = (
            entry.get("artist")
            or entry.get("creator")
            or entry.get("uploader")
            or entry.get("channel")
            or ""
        )
        channel = cls._clean_artist_label(raw_channel) if raw_channel else ""

        meta_track = (entry.get("track") or "").strip()
        meta_artist = (entry.get("artist") or "").strip()
        if meta_track and meta_artist and len(meta_track) < 70:
            return cls._clean_song_title(meta_track), cls._clean_artist_label(meta_artist)

        cleaned_title = cls._clean_song_title(raw_title)

        ch_c = re.sub(r"[^a-z0-9]+", "", (channel or "").lower())
        is_archive_lbl = bool(_ARCHIVE_LABEL_RE.search(raw_channel or ""))
        for delimiter in (" - ", " – ", " — "):
            if delimiter in cleaned_title:
                left, right = [p.strip() for p in cleaned_title.split(delimiter, 1)]
                if not left or not right:
                    continue
                l_c = re.sub(r"[^a-z0-9]+", "", left.lower())
                r_c = re.sub(r"[^a-z0-9]+", "", right.lower())
                if len(ch_c) >= 3 and (ch_c in r_c or r_c in ch_c):
                    return cls._clean_song_title(left), cls._clean_artist_label(right)
                if len(ch_c) >= 3 and (ch_c in l_c or l_c in ch_c):
                    return cls._clean_song_title(right), cls._clean_artist_label(left)
                if is_archive_lbl and 2 <= len(left) <= 45 and 2 <= len(right) <= 75:
                    return cls._clean_song_title(right), cls._clean_artist_label(left)
                return f"{left} - {right}", (channel or left)

        return cleaned_title, (channel or "Unknown Artist")

    @classmethod
    def _extract_artist(cls, entry: dict) -> str:
        _, artist = cls._parse_title_and_artist(entry)
        return artist

    @staticmethod
    def _has_unwanted_spinoff(raw_title: str, user_text: str) -> bool:
        raw_title_lower = (raw_title or "").lower().replace("\u0307", "")
        user_lower = (user_text or "").lower().replace("\u0307", "")
        if "live" not in user_lower and re.search(
            r"[\(\[]\s*live\b|\blive\s+(?:at|from|in|session|performance|version|ver\.?|concert)\b",
            raw_title_lower,
        ):
            return True
        if "remix" not in user_lower and "rmx" not in user_lower and re.search(r"\b(?:remix|rmx)\b", raw_title_lower):
            return True
        cand_spinoffs = {
            m.group(0).lower().strip("()[]_ ") for m in _SPINOFF_RE.finditer(raw_title_lower)
        }
        user_spinoffs = {
            m.group(0).lower().strip("()[]_ ") for m in _SPINOFF_RE.finditer(user_lower)
        }
        return bool(cand_spinoffs - user_spinoffs)

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        stop = {"the", "and", "feat", "official", "audio", "video", "song", "full", "from", "with"}
        cleaned = re.sub(r"\(.*?\)|\[.*?\]", " ", (text or "").lower())
        return {w for w in re.findall(r"[a-z0-9]{2,}", cleaned) if w not in stop}

    @classmethod
    def _score_metadata_candidate(
        cls,
        cand: dict,
        rank: int,
        target_title: str,
        target_artist: str,
        target_duration_ms: float | None,
    ) -> float:
        score = 0.0
        raw_title = cand.get("title") or ""
        raw_title_l = raw_title.lower()
        uploader_l = (cand.get("uploader") or cand.get("channel") or "").lower()
        target_t_l = (target_title or "").lower()
        user_ref = f"{target_title} {target_artist}"

        if cls._has_unwanted_spinoff(raw_title, user_ref):
            score -= 3000.0
        if _COMPILATION_RE.search(raw_title_l) and not _COMPILATION_RE.search(target_t_l):
            score -= 3000.0
        if "remix" in raw_title_l and "remix" not in target_t_l:
            score -= 1500.0
        if re.search(r"\b(?:live|acoustic|akustik|ac[uú]stico|acoustique|unplugged|stripped)\b", raw_title_l) and not re.search(
            r"\b(?:live|acoustic|akustik|ac[uú]stico|acoustique|unplugged|stripped)\b", target_t_l
        ):
            score -= 900.0
        if re.search(r"\bcover\b", raw_title_l) and "cover" not in target_t_l:
            score -= 2000.0

        t_words = cls._tokenize(target_title)
        c_words = cls._tokenize(raw_title)
        if t_words:
            overlap_ratio = len(t_words & c_words) / len(t_words)
            if overlap_ratio >= 0.85:
                score += 130.0
            elif overlap_ratio >= 0.5:
                score += 60.0
            else:
                score -= 1500.0

        artist_parts = [
            cls._clean_artist_label(p).lower()
            for p in re.split(r",|\bft\.?|\bfeat\.?|\s+&\s+|\s+x\s+", target_artist or "")
            if len(p.strip()) >= 2
        ]
        artist_in_uploader = any(a in uploader_l for a in artist_parts if len(a) >= 2)
        artist_in_title = any(a in raw_title_l for a in artist_parts if len(a) >= 2)
        exact_ch_match = any(uploader_l.strip() == a for a in artist_parts if len(a) >= 2)

        if exact_ch_match:
            score += 300.0
        elif artist_in_uploader:
            score += 220.0
        elif artist_in_title:
            # Title has artist name, but uploader is third-party -> heavy penalty if channel has no relation
            score -= 400.0
        elif artist_parts:
            score -= 1500.0

        is_lyric_ch = any(k in uploader_l for k in _LYRIC_REUPLOAD_CHANNELS)
        if is_lyric_ch and not artist_in_uploader:
            score -= 260.0
        elif "vevo" in uploader_l and not artist_in_uploader:
            score -= 500.0
        elif uploader_l.endswith("- topic") and artist_in_uploader:
            score += 220.0
        elif "vevo" in uploader_l and artist_in_uploader:
            score += 190.0
        elif re.search(r"\bofficial\s+audio\b", raw_title_l):
            score += 85.0
        elif re.search(r"\bofficial\b", raw_title_l):
            score += 40.0

        cand_dur = cand.get("duration")
        if cand_dur:
            if float(cand_dur) < 35:
                score -= 1500.0
            if target_duration_ms and target_duration_ms > 0:
                delta = abs(float(cand_dur) - (target_duration_ms / 1000.0))
                if delta <= 3.0:
                    score += 140.0
                elif delta <= 6.0:
                    score += 90.0
                elif delta <= 12.0:
                    score += 30.0
                elif delta > 20.0:
                    score -= min(600.0, delta * 12.0)

        score += max(0.0, 30.0 - rank * 5.0)
        views = int(cand.get("view_count") or 0)
        if views > 0:
            score += min(45.0, math.log10(max(1, views)) * 6.0)

        return score

    @classmethod
    def _pick_official_entry(cls, entries: list[dict], user_query: str) -> dict | None:
        u_low = (user_query or "").lower()
        clean_entries = []
        for e in entries:
            if not e:
                continue
            t = e.get("title") or ""
            dur = e.get("duration") or 0
            if cls._has_unwanted_spinoff(t, user_query):
                continue
            if _COMPILATION_RE.search(t) and not _COMPILATION_RE.search(u_low):
                continue
            if "remix" in t.lower() and "remix" not in u_low:
                continue
            if dur and float(dur) < 35 and "short" not in u_low:
                continue
            clean_entries.append(e)

        if not clean_entries:
            return entries[0] if entries else None

        top = clean_entries[0]
        top_title = (top.get("title") or "").lower()
        top_uploader = (top.get("uploader") or top.get("channel") or "").lower()
        top_views = int(top.get("view_count") or 0)

        title_artist = ""
        for sep in (" - ", " – ", " — "):
            if sep in top_title:
                title_artist = top_title.split(sep, 1)[0].strip()
                break
        artist_parts = [
            p.strip()
            for p in re.split(r",|\bft\.?|\bfeat\.?|\s+&\s+|\s+x\s+", title_artist)
            if len(p.strip()) >= 2
        ]

        is_lyric_reupload = any(k in top_uploader for k in _LYRIC_REUPLOAD_CHANNELS) or (
            bool(artist_parts)
            and not any(a in top_uploader for a in artist_parts)
            and "topic" not in top_uploader
            and "vevo" not in top_uploader
        )
        if not is_lyric_reupload:
            return top

        top_words = cls._tokenize(top_title)
        best_official = None
        best_score = 0

        for cand in clean_entries[1:]:
            c_title = (cand.get("title") or "").lower()
            c_uploader = (cand.get("uploader") or cand.get("channel") or "").lower()
            c_views = int(cand.get("view_count") or 0)
            if any(k in c_uploader for k in _LYRIC_REUPLOAD_CHANNELS):
                continue

            c_words = cls._tokenize(c_title)
            min_len = min(len(top_words), len(c_words))
            if min_len > 0 and len(top_words & c_words) < max(2, int(min_len * 0.6)):
                continue

            score = 0
            c_has_art = any(a in c_uploader for a in artist_parts)
            if c_has_art:
                score += 140
            if c_has_art and (c_uploader.endswith("- topic") or "vevo" in c_uploader):
                score += 90
            elif "vevo" in c_uploader and not c_has_art:
                score -= 400
            if top_views > 0 and c_views >= top_views * 2.5:
                score += 60
            elif c_views > top_views:
                score += 20

            if score > best_score:
                best_score = score
                best_official = cand

        return best_official if best_official is not None else top

    def _entry_to_dict(self, entry: dict) -> dict:
        clean_title, clean_artist = self._parse_title_and_artist(entry)
        thumbs = entry.get("thumbnails") or [{}]
        thumb = entry.get("thumbnail") or thumbs[-1].get("url", "")
        vid_id = str(entry.get("id") or "")
        webpage_url = entry.get("webpage_url") or entry.get("url", "")
        if vid_id and not webpage_url.startswith("http"):
            webpage_url = f"https://www.youtube.com/watch?v={vid_id}"
        headers = entry.get("http_headers") or {}
        ua = headers.get("User-Agent") or _DEFAULT_UA
        stream_target = entry.get("_local_ram_path") or entry.get("url", "")
        return {
            "stream_url": stream_target,
            "webpage_url": webpage_url,
            "title": clean_title,
            "raw_title": entry.get("title", ""),
            "artist": clean_artist,
            "duration": entry.get("duration") or 0,
            "extractor": entry.get("extractor", "YouTube"),
            "thumbnail": thumb,
            "user_agent": ua,
            "vid_id": vid_id,
        }

    async def _download_target(
        self, target: str, cache_key: str, force_redownload: bool = False
    ) -> dict | None:
        info = await self._extract_info(
            target, flat=False, download=True, force_redownload=force_redownload
        )
        entry = None
        if info:
            entries = info.get("entries")
            if entries is not None:
                entries = [e for e in entries if e]
                if entries:
                    entry = entries[0]
            elif info.get("url") or info.get("id") or info.get("_local_ram_path"):
                entry = info

        if not entry or (not entry.get("_local_ram_path") and not entry.get("url") and not entry.get("webpage_url")):
            return None

        res = self._entry_to_dict(entry)
        if not res.get("stream_url"):
            print(f"[yt-dlp] Empty stream_url after download for '{target}' (vid={res.get('vid_id', '')})", flush=True)
            return None
        _vault_store(cache_key, res, vid_id=res.get("vid_id", ""))
        return res

    async def _fast_single_resolve(
        self, search_str: str, user_query: str, bypass_cache: bool = False
    ) -> dict | None:
        global _CACHE_HITS, _CACHE_MISSES
        cache_key = search_str.strip().lower()
        if not bypass_cache:
            cached = _vault_lookup(cache_key)
            if cached:
                _CACHE_HITS += 1
                return cached

        _CACHE_MISSES += 1
        target = search_str

        if not search_str.startswith(("http://", "https://")):
            flat_q = (
                search_str
                if search_str.startswith(("ytsearch", "scsearch"))
                else f"ytsearch8:{search_str}"
            )
            flat_info = await self._extract_info(flat_q, flat=True, download=False)
            if flat_info and flat_info.get("entries"):
                chosen = self._pick_official_entry(flat_info["entries"], user_query)
                if chosen:
                    vid_id = chosen.get("id", "")
                    cand_url = chosen.get("url") or ""
                    target = (
                        cand_url
                        if cand_url.startswith("http")
                        else f"https://www.youtube.com/watch?v={vid_id}"
                    )
            else:
                target = f"ytsearch1:{search_str}"

        if os.environ.get("AUDIO_BACKEND", "native").strip().lower() == "lavalink":
            flat_res = await self._extract_info(target, flat=True, download=False)
            if flat_res:
                entries = flat_res.get("entries")
                entry = next((e for e in entries if e), None) if entries is not None else flat_res
                if entry:
                    res = self._entry_to_dict(entry)
                    _vault_store(cache_key, res, vid_id=res.get("vid_id", ""))
                    return res

        res = await self._download_target(target, cache_key, force_redownload=bypass_cache)
        if res:
            return res

        if not search_str.startswith("http"):
            sc_flat = await self._extract_info(f"scsearch4:{search_str}", flat=True, download=False)
            sc_entries = [e for e in (sc_flat.get("entries") or []) if e] if sc_flat else []
            sc_clean = [e for e in sc_entries if not self._has_unwanted_spinoff(e.get("title", ""), user_query)]
            pick = sc_clean[0] if sc_clean else (sc_entries[0] if sc_entries else None)
            if pick:
                sc_url = pick.get("webpage_url") or pick.get("url") or f"scsearch1:{search_str}"
                return await self._download_target(sc_url, cache_key)
        return None

    async def find_best_match(
        self, artist: str, title: str, spotify_duration_ms: float, bypass_cache: bool = False
    ) -> dict | None:
        global _CACHE_HITS, _CACHE_MISSES
        lead_artist = self._clean_artist_label(artist)
        clean_title = self._clean_song_title(title)
        query = (
            f"{lead_artist} - {clean_title}"
            if lead_artist and lead_artist != "Unknown Artist"
            else clean_title
        )
        cache_key = f"meta:{query.lower()}:{int((spotify_duration_ms or 0) // 1000)}"

        if not bypass_cache:
            cached = _vault_lookup(cache_key)
            if cached:
                _CACHE_HITS += 1
                return cached

        _CACHE_MISSES += 1
        flat_info = await self._extract_info(f"ytsearch6:{query}", flat=True, download=False)
        entries = [e for e in (flat_info.get("entries") or []) if e] if flat_info else []

        target_url = f"ytsearch1:{query}"
        if entries:
            ranked = sorted(
                enumerate(entries),
                key=lambda pair: self._score_metadata_candidate(
                    pair[1], pair[0], clean_title, artist, spotify_duration_ms
                ),
                reverse=True,
            )
            best_idx, best_cand = ranked[0]
            best_score = self._score_metadata_candidate(
                best_cand, best_idx, clean_title, artist, spotify_duration_ms
            )
            if best_score > -800.0:
                vid_id = best_cand.get("id", "")
                c_url = best_cand.get("url") or ""
                target_url = (
                    c_url if c_url.startswith("http") else f"https://www.youtube.com/watch?v={vid_id}"
                )

        res = await self._download_target(target_url, cache_key, force_redownload=bypass_cache)
        if res:
            res["provider"] = "YouTube Music"
            return res

        sc_res = await self._download_target(f"scsearch1:{query}", cache_key)
        if sc_res:
            sc_res["provider"] = "SoundCloud"
        return sc_res

    async def _recover_yt_song_seed(self, webpage_url: str, fallback_title: str) -> tuple[str, str]:
        """Extract real (artist, title) from YouTube Content-ID tags or description credits (any genre/edit)."""
        if not _is_youtube_url(webpage_url):
            return "", ""
        vid_m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", webpage_url or "")
        if not vid_m:
            return "", ""
        url = f"https://www.youtube.com/watch?v={vid_m.group(1)}"
        loop = asyncio.get_running_loop()

        def _fetch_meta():
            opts = {
                "quiet": True, "no_warnings": True, "noplaylist": True,
                "skip_download": True, "socket_timeout": 8,
                "geo_bypass": True, "cachedir": False, "source_address": "0.0.0.0",
                "ignore_no_formats_error": True,
            }
            proxy = os.environ.get("YT_PROXY", "").strip()
            if proxy:
                opts["proxy"] = proxy
            cookie_path = _prepare_ram_cookies()
            if cookie_path:
                opts["cookiefile"] = cookie_path
            try:
                with yt_dlp.YoutubeDL(opts) as ydl:
                    return ydl.extract_info(url, download=False) or {}
            except Exception:
                return {}

        info = await loop.run_in_executor(_YDL_EXECUTOR, _fetch_meta)
        if not isinstance(info, dict):
            return "", ""

        meta_t = str(info.get("track") or "").strip()
        meta_a = str(info.get("artist") or "").strip()
        if meta_t and meta_a:
            return self._clean_artist_label(meta_a), self._clean_song_title(meta_t)

        desc = str(info.get("description") or "")
        credit_re = re.compile(
            r"(?:^|\n)\s*(?:music|song|track|audio|bgm|soundtrack|ost)\s*[:=\-–—]+\s*([^\n]{3,120})",
            re.IGNORECASE,
        )
        for m in credit_re.finditer(desc):
            line = m.group(1).strip()
            for sep in (" - ", " – ", " — "):
                if sep in line:
                    left, right = [p.strip() for p in line.split(sep, 1)]
                    right = re.split(
                        r"\s*[|\(]|(?:\s+(?:software|footage|edit)\b)",
                        right, maxsplit=1, flags=re.IGNORECASE,
                    )[0].strip()
                    left = re.sub(r"\b(?:ft\.?|feat\.?)\s+.*$", "", left, flags=re.IGNORECASE).strip()
                    if 2 <= len(left) <= 45 and 2 <= len(right) <= 60:
                        return self._clean_artist_label(left), self._clean_song_title(right)
            if " by " in line.lower():
                parts = re.split(r"\s+by\s+", line, maxsplit=1, flags=re.IGNORECASE)
                if len(parts) == 2:
                    t_p = re.split(r"\s*[|\(]", parts[0], maxsplit=1)[0].strip()
                    a_p = re.split(r"\s*[|\(,]", parts[1], maxsplit=1)[0].strip()
                    if 2 <= len(a_p) <= 45 and 2 <= len(t_p) <= 60:
                        return self._clean_artist_label(a_p), self._clean_song_title(t_p)

        raw_t = str(info.get("title") or fallback_title or "")
        for sep in (" - ", " – ", " — "):
            if sep in raw_t:
                left, right = [p.strip() for p in raw_t.split(sep, 1)]
                right = re.split(r"\s*[|\(\[]", right, maxsplit=1)[0].strip()
                if 2 <= len(left) <= 40 and 2 <= len(right) <= 50:
                    return self._clean_artist_label(left), self._clean_song_title(right)
        return "", ""

    async def _fetch_rb_features(self, sess: aiohttp.ClientSession, artist: str, title: str, is_seed: bool = False) -> dict | None:
        global _RB_COOLDOWN_UNTIL
        if not artist or not title or artist == "Unknown Artist":
            return None
        key = (re.sub(r"^the\s+", "", artist.strip().lower()), self._clean_song_title(title).lower())
        if key in _RB_FEAT_CACHE:
            return _RB_FEAT_CACHE[key]
        if time.time() < _RB_COOLDOWN_UNTIL:
            return None
        if len(_RB_FEAT_CACHE) > 512:
            _RB_FEAT_CACHE.clear()

        async with _get_rb_sem():
            if time.time() < _RB_COOLDOWN_UNTIL:
                return None
            rb_id = ""
            clean_t = self._clean_song_title(title)
            hdrs = {"Accept": "application/json"}
            try:
                q = urllib.parse.urlencode({"searchText": clean_t, "size": "20"})
                async with sess.get(f"https://api.reccobeats.com/v1/track/search?{q}", headers=hdrs, timeout=aiohttp.ClientTimeout(total=6.0)) as r:
                    if r.status == 429:
                        _RB_COOLDOWN_UNTIL = time.time() + 30.0
                        return None
                    if r.status == 200:
                        items = ((await r.json(content_type=None)) or {}).get("content") or []
                        best = None
                        for it in items:
                            tt = str(it.get("trackTitle") or "").lower()
                            if self._has_unwanted_spinoff(tt, f"{clean_t} {artist}"):
                                continue
                            if _rb_artist_matches(artist, it.get("artists") or []):
                                if best is None or int(it.get("popularity") or 0) > int(best.get("popularity") or 0):
                                    best = it
                        if best and best.get("id"):
                            rb_id = str(best["id"])

                if not rb_id and is_seed:
                    aq = urllib.parse.urlencode({"searchText": artist, "size": "8"})
                    async with sess.get(f"https://api.reccobeats.com/v1/artist/search?{aq}", headers=hdrs, timeout=aiohttp.ClientTimeout(total=6.0)) as ra:
                        if ra.status == 429:
                            _RB_COOLDOWN_UNTIL = time.time() + 30.0
                            return None
                        if ra.status == 200:
                            arts = ((await ra.json(content_type=None)) or {}).get("content") or []
                            pa = next((x for x in arts if str(x.get("name") or "").strip().lower() == artist.lower()), arts[0] if arts else None)
                            if pa and pa.get("id"):
                                async with sess.get(f"https://api.reccobeats.com/v1/artist/{pa['id']}/track?page=0&size=50", headers=hdrs, timeout=aiohttp.ClientTimeout(total=6.0)) as rt:
                                    if rt.status == 200:
                                        rows = ((await rt.json(content_type=None)) or {}).get("content") or []
                                        best = None
                                        for it in rows:
                                            tt = str(it.get("trackTitle") or "").lower()
                                            if clean_t.lower() in tt and not self._has_unwanted_spinoff(tt, f"{clean_t} {artist}"):
                                                if best is None or int(it.get("popularity") or 0) > int(best.get("popularity") or 0):
                                                    best = it
                                        if best and best.get("id"):
                                            rb_id = str(best["id"])

                if not rb_id:
                    _RB_FEAT_CACHE[key] = None
                    return None

                await asyncio.sleep(0.12)
                async with sess.get(f"https://api.reccobeats.com/v1/track/{rb_id}/audio-features", headers=hdrs, timeout=aiohttp.ClientTimeout(total=6.0)) as rf:
                    if rf.status == 429:
                        _RB_COOLDOWN_UNTIL = time.time() + 30.0
                        return None
                    if rf.status == 200:
                        feats = await rf.json(content_type=None)
                        if isinstance(feats, dict) and feats.get("energy") is not None:
                            _RB_FEAT_CACHE[key] = feats
                            return feats
            except Exception:
                return None
            _RB_FEAT_CACHE[key] = None
            return None

    async def get_autoplay_candidates(self, webpage_url: str, title: str, artist: str) -> list[dict]:
        """Genre-agnostic song radio: Seed Recovery -> optional Last.fm API -> Deezer+ReccoBeats mood rerank -> iTunes -> cookieless YT."""
        lead_a = self._clean_artist_label(artist)
        clean_t = self._clean_song_title(title)
        user_ref = f"{clean_t} {lead_a}"
        sess = _get_radio_session()

        seed_artists: list[str] = []
        if lead_a and lead_a != "Unknown Artist":
            seed_artists.append(lead_a)
        feat_m = re.search(r"\b(?:ft\.?|feat\.?)\s+([^\)\]\-]+)", title or "", re.IGNORECASE)
        if feat_m:
            for part in re.split(r",|\s+&\s+|\s+and\s+", feat_m.group(1), flags=re.IGNORECASE):
                p = self._clean_artist_label(part)
                if p and p != "Unknown Artist" and p.lower() not in {s.lower() for s in seed_artists}:
                    seed_artists.append(p)
        for extra in (artist or "").split(",")[1:]:
            p = self._clean_artist_label(extra)
            if p and p != "Unknown Artist" and p.lower() not in {s.lower() for s in seed_artists}:
                seed_artists.append(p)
        seed_lowers = {s.lower() for s in seed_artists}

        def _bucket(rows: list[tuple[float, dict]], ref_text: str) -> list[dict]:
            diff_a: list[tuple[float, dict]] = []
            same_a: list[tuple[float, dict]] = []
            seen: set[str] = set()
            for sc, item in rows:
                t_n = (item.get("title") or "").strip()
                a_n = (item.get("artist") or "").strip()
                if not t_n or not a_n or a_n.lower() == "unknown artist":
                    continue
                if self._has_unwanted_spinoff(t_n, ref_text) or _COMPILATION_RE.search(t_n):
                    continue
                k = f"{t_n.lower()}::{a_n.lower()}"
                if k in seen:
                    continue
                seen.add(k)
                if any((sl in a_n.lower() or a_n.lower() in sl) for sl in seed_lowers):
                    same_a.append((sc, item))
                else:
                    diff_a.append((sc, item))
            diff_a.sort(key=lambda pair: pair[0], reverse=True)
            same_a.sort(key=lambda pair: pair[0], reverse=True)
            return [it for _s, it in (diff_a + same_a)]

        async def _find_deezer_artist_id(name: str) -> int:
            if not name or name == "Unknown Artist":
                return 0
            try:
                async with sess.get(f"https://api.deezer.com/search/artist?q={urllib.parse.quote(name)}&limit=5") as r1:
                    if r1.status == 200:
                        adata = (await r1.json(content_type=None)).get("data") or []
                        if adata:
                            exact = [x for x in adata if str(x.get("name") or "").strip().lower() == name.lower()]
                            best_a = max(exact or adata, key=lambda x: int(x.get("nb_fan") or 0))
                            # Avoid mapping a random edit channel like "TheNerdMaster" to an unrelated artist
                            bname = str(best_a.get("name") or "").strip().lower()
                            if exact or (name.lower() in bname or bname in name.lower()):
                                return int(best_a["id"])
            except Exception:
                pass
            return 0

        async def _try_lastfm_api(ca: str, ct: str, ref_text: str) -> list[dict]:
            api_key = os.environ.get("LASTFM_API_KEY", "").strip()
            if not api_key or not ca or not ct or ca == "Unknown Artist":
                return []
            try:
                q = urllib.parse.urlencode({
                    "method": "track.getsimilar", "artist": ca, "track": ct,
                    "autocorrect": "1", "limit": "25", "api_key": api_key, "format": "json",
                })
                async with sess.get(f"https://ws.audioscrobbler.com/2.0/?{q}") as r:
                    if r.status != 200:
                        return []
                    tracks = (((await r.json(content_type=None)) or {}).get("similartracks") or {}).get("track") or []
                rows = []
                for tr in tracks:
                    tn = str(tr.get("name") or "").strip()
                    an = str((tr.get("artist") or {}).get("name") or "").strip()
                    if tn and an:
                        rows.append((float(tr.get("match") or 0.0), {
                            "title": tn, "artist": an, "uploader": an,
                            "duration": int(tr.get("duration") or 0), "url": "", "thumbnail": "",
                        }))
                return _bucket(rows, ref_text)
            except Exception:
                return []

        # 1. Optional Last.fm API if operator configured LASTFM_API_KEY
        lfm = await _try_lastfm_api(lead_a, clean_t, user_ref)
        if len(lfm) >= 3:
            print(f"[autoplay] seed=({lead_a} - {clean_t}) source=lastfm_api count={len(lfm)}", flush=True)
            return lfm

        # 2. Check Deezer artist match; if miss (fan edits/AMVs/re-uploads), recover real song via YT Content-ID/description
        resolved_ids: list[int] = []
        for sa in seed_artists[:2]:
            aid = await _find_deezer_artist_id(sa)
            if aid and aid not in resolved_ids:
                resolved_ids.append(aid)
                break

        if not resolved_ids and _is_youtube_url(webpage_url):
            rec_a, rec_t = await self._recover_yt_song_seed(webpage_url, title)
            if rec_a and rec_t:
                for cand_a, cand_t in ((rec_a, rec_t), (rec_t, rec_a)):
                    if cand_a.lower() == lead_a.lower() and cand_t.lower() == clean_t.lower():
                        continue
                    aid = await _find_deezer_artist_id(cand_a)
                    if aid:
                        lead_a, clean_t = cand_a, cand_t
                        user_ref = f"{clean_t} {lead_a}"
                        seed_artists = [lead_a]
                        seed_lowers = {lead_a.lower()}
                        resolved_ids = [aid]
                        lfm_r = await _try_lastfm_api(lead_a, clean_t, user_ref)
                        if len(lfm_r) >= 3:
                            print(f"[autoplay] seed=({lead_a} - {clean_t}) source=lastfm_recovered count={len(lfm_r)}", flush=True)
                            return lfm_r
                        break

        # 3. Primary zero-key engine: Deezer Artist Radio (limit=40) + ReccoBeats audio-feature mood & popularity rerank
        dz_rows: list[tuple[float, dict]] = []
        for aid in resolved_ids[:2]:
            try:
                async with sess.get(f"https://api.deezer.com/artist/{aid}/radio?limit=40") as r2:
                    if r2.status == 200:
                        for tr in (await r2.json(content_type=None)).get("data") or []:
                            an = ((tr.get("artist") or {}).get("name") or "").strip()
                            dz_rows.append((float(tr.get("rank") or 0), {
                                "title": (tr.get("title") or "").strip(), "artist": an, "uploader": an,
                                "duration": int(tr.get("duration") or 0), "url": tr.get("link") or "",
                                "thumbnail": (tr.get("album") or {}).get("cover_big") or "",
                                "_dz_rank": float(tr.get("rank") or 0),
                            }))
                if len(dz_rows) < 6:
                    async with sess.get(f"https://api.deezer.com/artist/{aid}/related?limit=10") as r3:
                        if r3.status == 200:
                            for ra in ((await r3.json(content_type=None)).get("data") or [])[:4]:
                                async with sess.get(f"https://api.deezer.com/artist/{ra['id']}/top?limit=3") as r4:
                                    if r4.status == 200:
                                        for tr in (await r4.json(content_type=None)).get("data") or []:
                                            an = ((tr.get("artist") or {}).get("name") or ra.get("name") or "").strip()
                                            dz_rows.append((float(tr.get("rank") or 0), {
                                                "title": (tr.get("title") or "").strip(), "artist": an, "uploader": an,
                                                "duration": int(tr.get("duration") or 0), "url": tr.get("link") or "",
                                                "thumbnail": (tr.get("album") or {}).get("cover_big") or "",
                                                "_dz_rank": float(tr.get("rank") or 0),
                                            }))
            except Exception as exc:
                print(f"[autoplay] Deezer radio warning: {exc}", flush=True)

        ranked_dz = _bucket(dz_rows, user_ref)
        if ranked_dz:
            diff_pool = [it for it in ranked_dz if not any(sl in it["artist"].lower() for sl in seed_lowers)]
            rerank_pool = (diff_pool or ranked_dz)[:10]
            seed_f = await self._fetch_rb_features(sess, lead_a, clean_t, is_seed=True)
            if seed_f:
                cand_feats = await asyncio.gather(
                    *(self._fetch_rb_features(sess, it["artist"], it["title"], is_seed=False) for it in rerank_pool)
                )
                max_rank = max((float(it.get("_dz_rank") or 0.0) for it in rerank_pool), default=1.0) or 1.0
                scored_rb: list[tuple[float, dict]] = []
                matched_ids: set[int] = set()
                for it, cf in zip(rerank_pool, cand_feats):
                    if cf:
                        rank_norm = float(it.get("_dz_rank") or 0.0) / max_rank
                        mood_score = _rb_feature_dist(seed_f, cf) - (0.18 * rank_norm)
                        scored_rb.append((mood_score, it))
                        matched_ids.add(id(it))
                if scored_rb:
                    scored_rb.sort(key=lambda pair: pair[0])
                    tail = [it for it in ranked_dz if id(it) not in matched_ids]
                    final_list = [it for _s, it in scored_rb] + tail
                    print(f"[autoplay] seed=({lead_a} - {clean_t}) source=deezer+reccobeats matched={len(scored_rb)}/{len(rerank_pool)} count={len(final_list)}", flush=True)
                    return final_list
            print(f"[autoplay] seed=({lead_a} - {clean_t}) source=deezer count={len(ranked_dz)}", flush=True)
            return ranked_dz

        # 4. Fallback: iTunes genre search
        _GENERIC_GENRES = {"soundtrack", "original score", "tv soundtrack", "video game", "musical", "children's music"}
        if lead_a and lead_a != "Unknown Artist":
            it_rows: list[tuple[float, dict]] = []
            try:
                q_term = urllib.parse.quote(f"{clean_t} {lead_a}".strip())
                async with sess.get(f"https://itunes.apple.com/search?term={q_term}&entity=song&limit=1&country=IN") as r_g:
                    if r_g.status == 200:
                        g_res = (await r_g.json(content_type=None)).get("results") or []
                        genre = (g_res[0].get("primaryGenreName") or "").strip() if g_res else ""
                        if genre and genre.lower() not in _GENERIC_GENRES:
                            async with sess.get(f"https://itunes.apple.com/search?term={urllib.parse.quote(genre)}&entity=song&limit=25&country=IN") as r_s:
                                if r_s.status == 200:
                                    for s in (await r_s.json(content_type=None)).get("results") or []:
                                        an = (s.get("artistName") or "").strip()
                                        it_rows.append((0.0, {
                                            "title": (s.get("trackName") or "").strip(), "artist": an, "uploader": an,
                                            "duration": int((s.get("trackTimeMillis") or 0) // 1000),
                                            "url": s.get("trackViewUrl") or "",
                                            "thumbnail": (s.get("artworkUrl100") or "").replace("100x100", "600x600"),
                                        }))
            except Exception as exc:
                print(f"[autoplay] iTunes genre warning: {exc}", flush=True)
            ranked_it = _bucket(it_rows, user_ref)
            if ranked_it:
                print(f"[autoplay] seed=({lead_a} - {clean_t}) source=itunes count={len(ranked_it)}", flush=True)
                return ranked_it

        # 5. Last resort: cookieless YT mix (player.py forces official find_best_match on untrusted uploaders)
        loop = asyncio.get_running_loop()
        vid_match = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{11})", webpage_url or "")
        if vid_match:
            vid_id = vid_match.group(1)

            def _fetch_yt_mix(mix_url: str):
                opts = {
                    "quiet": True, "no_warnings": True, "extract_flat": True,
                    "noplaylist": False, "playlist_items": "2-20", "socket_timeout": 8,
                    "geo_bypass": True, "cachedir": False, "source_address": "0.0.0.0",
                }
                proxy = os.environ.get("YT_PROXY", "").strip()
                if proxy:
                    opts["proxy"] = proxy
                try:
                    with yt_dlp.YoutubeDL(opts) as ydl:
                        info = ydl.extract_info(mix_url, download=False)
                        return [e for e in (info.get("entries") or []) if e] if info else []
                except Exception:
                    return []

            for mix_url in (
                f"https://music.youtube.com/watch?v={vid_id}&list=RDAMVM{vid_id}",
                f"https://www.youtube.com/watch?v={vid_id}&list=RD{vid_id}",
            ):
                mix_entries = await loop.run_in_executor(_YDL_EXECUTOR, _fetch_yt_mix, mix_url)
                if len(mix_entries) >= 3:
                    print(f"[autoplay] seed=({lead_a} - {clean_t}) source=ytmix_lastresort count={len(mix_entries)}", flush=True)
                    return mix_entries

        info = await self._extract_info(f"ytsearch8:{lead_a} official audio", flat=True)
        return [e for e in (info.get("entries") or []) if e] if info else []

    async def prefetch_to_ram_subprocess(
        self, artist: str, title: str, duration_ms: float = 0, direct_url: str = ""
    ) -> dict | None:
        """Zero-GIL lookahead pre-downloader into the persistent Top-100 NVMe Vault."""
        lead_artist = self._clean_artist_label(artist)
        clean_title = self._clean_song_title(title)
        query = f"{lead_artist} - {clean_title}".strip(" -")
        cache_key = (
            direct_url.lower()
            if direct_url
            else f"meta:{query.lower()}:{int((duration_ms or 0) // 1000)}"
        )

        cached = _vault_lookup(cache_key)
        if cached:
            return cached

        if direct_url:
            target_url = direct_url
        else:
            flat_info = await self._extract_info(f"ytsearch6:{query}", flat=True, download=False)
            entries = [e for e in (flat_info.get("entries") or []) if e] if flat_info else []
            if not entries:
                return None

            ranked = sorted(
                enumerate(entries),
                key=lambda pair: self._score_metadata_candidate(
                    pair[1], pair[0], clean_title, artist, duration_ms
                ),
                reverse=True,
            )
            best_cand = ranked[0][1]
            vid_id = best_cand.get("id", "")
            c_url = best_cand.get("url") or ""
            target_url = c_url if c_url.startswith("http") else f"https://www.youtube.com/watch?v={vid_id}"

        cookie_path = _prepare_ram_cookies()
        outtmpl = os.path.join(_AUDIO_VAULT_DIR, "%(id)s.%(ext)s")

        cmd = [
            sys.executable, "-m", "yt_dlp",
            "--no-playlist", "--quiet", "--no-warnings", "--no-cache-dir", "--force-ipv4",
            "--format", "bestaudio[ext=webm]/bestaudio[ext=m4a]/bestaudio/best[height<=480]/best",
            "--http-chunk-size", "10M",
            "--match-filter", f"duration < {_MAX_DOWNLOAD_SECONDS} & !is_live",
            "--output", outtmpl,
            "--print-json",
            target_url,
        ]
        proxy = os.environ.get("YT_PROXY", "").strip()
        if proxy:
            cmd.extend(["--proxy", proxy])
        if cookie_path:
            cmd.extend(["--cookies", cookie_path])

        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=18.0)
            if proc.returncode != 0 or not stdout:
                return None

            line = stdout.decode("utf-8", errors="ignore").strip().splitlines()[-1]
            entry = json.loads(line)
            dl_id = str(entry.get("id") or "")
            if dl_id:
                matches = [
                    m for m in glob.glob(os.path.join(_AUDIO_VAULT_DIR, f"{dl_id}.*"))
                    if not m.endswith(".part") and os.path.getsize(m) > 1024
                ]
                if matches:
                    entry["_local_ram_path"] = matches[0]

            if not entry.get("_local_ram_path"):
                return None

            res = self._entry_to_dict(entry)
            res["provider"] = "YouTube Music"
            _vault_store(cache_key, res, vid_id=dl_id)
            return res
        except Exception:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except Exception:
                    pass
            return None

    async def resolve_query(self, query: str, requester) -> list[Track]:
        raw_q = (query or "").strip()
        if not raw_q:
            return []

        if is_url(raw_q) and is_shortlink(raw_q):
            raw_q = await expand_url(raw_q)

        # 1. Spotify Tracks (Odesli ISRC exact + fallback), Albums & Playlists
        if is_spotify_url(raw_q):
            kind, _sid = parse_spotify_url(raw_q)
            if kind == "track":
                odesli_task = asyncio.create_task(resolve_odesli_track(raw_q))
                sp_task = asyncio.create_task(resolve_spotify_link(raw_q, max_tracks=int(os.environ.get("MAX_QUEUE_SIZE", "100"))))
                odesli, sp_list = await asyncio.gather(odesli_task, sp_task)
                meta = sp_list[0] if sp_list else (odesli or {})
                direct_yt = (odesli or {}).get("direct_yt_url", "")
                if direct_yt:
                    dl = await self._download_target(direct_yt, direct_yt.lower())
                    if dl:
                        return [
                            Track(
                                title=meta.get("title") or dl["title"],
                                artist=meta.get("artist") or dl["artist"],
                                duration=dl["duration"] or ((meta.get("duration_ms") or 0) / 1000.0),
                                stream_url=dl["stream_url"],
                                webpage_url=dl["webpage_url"],
                                source_url=raw_q,
                                requester=requester,
                                provider="Spotify (ISRC Exact)",
                                thumbnail=meta.get("thumbnail") or dl["thumbnail"],
                                user_agent=dl.get("user_agent", _DEFAULT_UA),
                            )
                        ]
                if sp_list:
                    m = sp_list[0]
                    return [
                        Track(
                            title=m.get("title", "Unknown Title"),
                            artist=m.get("artist", "Unknown Artist"),
                            duration=(m.get("duration_ms") or 0) / 1000.0,
                            stream_url="",
                            webpage_url=m.get("url", raw_q),
                            source_url=raw_q,
                            requester=requester,
                            provider="Spotify",
                            thumbnail=m.get("thumbnail", ""),
                        )
                    ]
                return []

            spotify_tracks = await resolve_spotify_link(raw_q, max_tracks=int(os.environ.get("MAX_QUEUE_SIZE", "100")))
            if not spotify_tracks:
                return []
            return [
                Track(
                    title=m.get("title", ""),
                    artist=m.get("artist") or "Unknown Artist",
                    duration=(m.get("duration_ms") or 0) / 1000.0,
                    stream_url="",
                    webpage_url=m.get("url", raw_q),
                    source_url=raw_q,
                    requester=requester,
                    provider="Spotify",
                    thumbnail=m.get("thumbnail", ""),
                )
                for m in spotify_tracks if m.get("title")
            ]

        # 2. YouTube & YouTube Music Playlists
        if is_yt_playlist_url(raw_q):
            max_q = int(os.environ.get("MAX_QUEUE_SIZE", 100))
            pl_info = await self._extract_info(
                raw_q, flat=True, download=False, playlist_limit=max_q
            )
            entries = [e for e in (pl_info.get("entries") or []) if e] if pl_info else []
            tracks = []
            for e in entries[:max_q]:
                vid_id = e.get("id", "")
                w_url = (
                    e.get("url")
                    if (e.get("url") or "").startswith("http")
                    else f"https://www.youtube.com/watch?v={vid_id}"
                )
                ct, ca = self._parse_title_and_artist(e)
                thumbs = e.get("thumbnails") or [{}]
                thumb = e.get("thumbnail") or thumbs[-1].get("url", "")
                tracks.append(
                    Track(
                        title=ct,
                        artist=ca,
                        duration=e.get("duration") or 0,
                        stream_url="",
                        webpage_url=w_url,
                        source_url=raw_q,
                        requester=requester,
                        provider="YouTube Playlist",
                        thumbnail=thumb,
                    )
                )
            if tracks:
                return tracks

        # 3. Universal Platforms (Amazon Music, Apple Music, Deezer, JioSaavn, Gaana, Wynk, Tidal...)
        if is_universal_music_url(raw_q):
            uni_tracks = await resolve_universal_link(raw_q, max_tracks=int(os.environ.get("MAX_QUEUE_SIZE", "100")))
            if not uni_tracks:
                return []
            if len(uni_tracks) == 1 and uni_tracks[0].get("direct_yt_url"):
                m = uni_tracks[0]
                dl = await self._download_target(m["direct_yt_url"], m["direct_yt_url"].lower())
                if dl:
                    return [
                        Track(
                            title=m.get("title") or dl["title"],
                            artist=m.get("artist") or dl["artist"],
                            duration=dl["duration"] or ((m.get("duration_ms") or 0) / 1000.0),
                            stream_url=dl["stream_url"],
                            webpage_url=dl["webpage_url"],
                            source_url=raw_q,
                            requester=requester,
                            provider="Universal ISRC",
                            thumbnail=m.get("thumbnail") or dl["thumbnail"],
                            user_agent=dl.get("user_agent", _DEFAULT_UA),
                        )
                    ]
            return [
                Track(
                    title=m.get("title", ""),
                    artist=m.get("artist") or "Unknown Artist",
                    duration=(m.get("duration_ms") or 0) / 1000.0,
                    stream_url="",
                    webpage_url=m.get("url") or raw_q,
                    source_url=raw_q,
                    requester=requester,
                    provider="Universal",
                    thumbnail=m.get("thumbnail", ""),
                )
                for m in uni_tracks if m.get("title")
            ]

        # 4. Native yt-dlp URL OR Plain-Text Search
        res = await self._fast_single_resolve(raw_q, raw_q)
        if not res:
            return []

        return [
            Track(
                title=res["title"],
                artist=res["artist"],
                duration=res["duration"],
                stream_url=res["stream_url"],
                webpage_url=res["webpage_url"],
                source_url=raw_q,
                requester=requester,
                provider=res["extractor"],
                thumbnail=res["thumbnail"],
                user_agent=res.get("user_agent", _DEFAULT_UA),
            )
        ]

    resolve = resolve_query

    @staticmethod
    def create_audio_source(
        url: str,
        volume: float = 1.0,
        seek_to: float | None = None,
        user_agent: str | None = None,
        dsp_mode: str = "studio",
    ):
        ffmpeg_path = get_ffmpeg_executable()
        options = build_ffmpeg_options(dsp_mode)
        is_local_file = os.path.isfile(url)

        if is_local_file:
            before_options = (
                f"-nostdin -ss {float(seek_to):.2f}"
                if (seek_to is not None and float(seek_to) > 0)
                else "-nostdin"
            )
            valid = os.path.getsize(url) > 1024
        else:
            before_options = (
                "-nostdin -rw_timeout 5000000 -reconnect 1 -reconnect_streamed 1 "
                "-reconnect_on_network_error 1 -reconnect_delay_max 5"
            )
            if seek_to is not None and float(seek_to) > 0:
                before_options = f"{before_options} -ss {float(seek_to):.2f}"
            valid = bool(url)

        pcm_source = discord.FFmpegPCMAudio(
            url,
            executable=ffmpeg_path,
            before_options=before_options,
            options=options,
        )
        return StudioPCMVolumeSource(pcm_source, volume=volume, valid=valid)
