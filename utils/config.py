"""Neutral SoundDeck configuration, auto hardware detection, and i18n loader."""
import os
import json
import platform
import discord

try:
    import psutil
except ImportError:
    psutil = None

BOT_MODE = os.environ.get("BOT_MODE", "single").strip().lower()
if BOT_MODE not in ("single", "fleet", "public"):
    BOT_MODE = "single"

AUDIO_BACKEND = os.environ.get(
    "AUDIO_BACKEND", "lavalink" if BOT_MODE == "public" else "native"
).strip().lower()
if AUDIO_BACKEND not in ("native", "lavalink"):
    AUDIO_BACKEND = "native"

ENABLE_PREFIX_COMMANDS = os.environ.get(
    "ENABLE_PREFIX_COMMANDS", "false" if BOT_MODE == "public" else "true"
).strip().lower() in ("1", "true", "yes", "on")

BOT_OWNER_IDS: set[int] = {
    int(x.strip()) for x in os.environ.get("BOT_OWNER_IDS", "").split(",") if x.strip().isdigit()
}
ALLOWED_GUILD_IDS: set[int] = {
    int(x.strip()) for x in os.environ.get("ALLOWED_GUILD_IDS", "").split(",") if x.strip().isdigit()
}
MAX_CUSTOM_THEMES: int = int(os.environ.get("MAX_CUSTOM_THEMES", "24" if BOT_MODE == "public" else "100"))

_LOCALE_CACHE: dict[str, str] = {}


def load_locale(code: str | None = None) -> dict[str, str]:
    global _LOCALE_CACHE
    if _LOCALE_CACHE:
        return _LOCALE_CACHE
    lang = (code or os.environ.get("LOCALE", "en")).strip().lower()
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "locales")
    for cand in (lang, "en"):
        path = os.path.join(base, f"{cand}.json")
        if os.path.isfile(path):
            try:
                _LOCALE_CACHE = json.load(open(path, "r", encoding="utf-8"))
                return _LOCALE_CACHE
            except Exception:
                pass
    return {}


def t(key: str, default: str = "") -> str:
    return load_locale().get(key, default or key)


def detect_cpu_label() -> str:
    env_cpu = os.environ.get("HOST_CPU", "").strip()
    if env_cpu:
        return env_cpu
    try:
        if os.path.isfile("/proc/cpuinfo"):
            for line in open("/proc/cpuinfo", "r", encoding="utf-8", errors="ignore"):
                if "model name" in line.lower() and ":" in line:
                    return line.split(":", 1)[1].strip()[:48]
    except Exception:
        pass
    cores = os.cpu_count() or 1
    return f"{cores}-Core {platform.machine() or 'CPU'}"


def detect_ram_mb() -> int:
    env_ram = os.environ.get("HOST_RAM_MB", "").strip()
    if env_ram.isdigit():
        return int(env_ram)
    if psutil:
        try:
            return int(psutil.virtual_memory().total / (1024 * 1024))
        except Exception:
            pass
    return 0


_EMOJI_KEYS = (
    "eq_live", "eq_mono", "loading", "knob", "knob_mono", "prev", "play", "pause", "skip",
    "like_off", "like_on", "stop", "loop", "shuffle", "autoplay",
    "queue", "logs", "vol", "mute", "dsp", "user", "lyrics",
    "cpu", "ram", "net", "clock", "trash", "fire", "pg_prev", "pg_next",
)


class BotBrandConfig:
    """Holds branding, banner, and custom emoji config for a bot slot."""

    def __init__(self, slot: int):
        p = f"BOT_{slot}"
        default_hex = os.environ.get("DEFAULT_THEME_COLOR", "#00E5FF")
        default_theme = os.environ.get("DEFAULT_THEME_NAME", "sounddeck").strip().lower()
        self.slot = slot
        self.token = (os.environ.get(f"{p}_TOKEN") or (os.environ.get("DISCORD_TOKEN") if slot == 1 else "") or "").strip()
        self.guild_id = (os.environ.get(f"{p}_GUILD_ID") or (os.environ.get("ALLOWED_GUILD_ID") if slot == 1 else "") or "").strip()
        self.prefix = (os.environ.get(f"{p}_PREFIX") or os.environ.get("PREFIX") or "p").strip()
        self.name = (os.environ.get(f"{p}_NAME") or "SOUNDDECK").strip()
        self.footer = (os.environ.get(f"{p}_FOOTER") or f"{self.name} • Studio Sound 48kHz").strip()
        self.idle_status = (os.environ.get(f"{p}_IDLE_STATUS") or f"Studio Sound • {self.name}").strip()
        self.stream_url = (os.environ.get(f"{p}_STREAM_URL") or "https://www.twitch.tv/discord").strip()
        self.color = discord.Color(self._parse_hex(os.environ.get(f"{p}_COLOR"), self._parse_hex(default_hex, 0x00E5FF)))
        self.error_color = discord.Color(self._parse_hex(os.environ.get(f"{p}_ERROR_COLOR"), 0xE74C3C))
        self.symbol = (os.environ.get(f"{p}_SYMBOL") or "✦").strip()
        self.vc_icon = (os.environ.get(f"{p}_VC_ICON") or self.symbol).strip()
        self.pipeline = (os.environ.get(f"{p}_PIPELINE") or "48kHz Stereo Opus").strip()
        self.asset_theme = (os.environ.get(f"{p}_ASSET_THEME") or default_theme).strip().lower()
        self.bar_fill = (os.environ.get(f"{p}_BAR_FILL") or "━").strip()
        self.bar_knob = (os.environ.get(f"{p}_BAR_KNOB") or "🔘").strip()
        self.bar_empty = (os.environ.get(f"{p}_BAR_EMPTY") or "─").strip()
        self.banner_url = (os.environ.get(f"{p}_BANNER_URL") or "").strip()
        self.paused_banner_url = (os.environ.get(f"{p}_PAUSED_BANNER_URL") or "").strip()
        self._emojis: dict[str, str] = {}
        for key in _EMOJI_KEYS:
            val = (os.environ.get(f"{p}_EMOJI_{key.upper()}") or os.environ.get(f"EMOJI_{key.upper()}") or "").strip()
            if val:
                self._emojis[key] = val

    @property
    def hex_color(self) -> str:
        return f"#{self.color.value:06X}"

    def emoji(self, key: str, fallback: str = "") -> str:
        return self._emojis.get(key, fallback)

    @staticmethod
    def _parse_hex(val: str | None, default: int) -> int:
        if not val:
            return default
        clean = val.strip().lower().replace("#", "").removeprefix("0x")
        try:
            return int(clean, 16)
        except ValueError:
            return default


async def get_guild_color(brand, guild_id: int | None) -> discord.Color:
    """Return per-guild custom accent color if configured via /config, else bot brand color."""
    if not guild_id:
        return brand.color
    try:
        from utils.database import db
        gs = await db.get_guild_settings(guild_id)
        hex_c = (gs.get("accent_color") or "").strip().lstrip("#").removeprefix("0x")
        if len(hex_c) == 6:
            return discord.Color(int(hex_c, 16))
    except Exception:
        pass
    return brand.color


def get_color_dot(hex_color: str | None) -> str:
    """Return matching colored dot for any hex color."""
    if not hex_color:
        return "🔘"
    c = hex_color.strip().lstrip("#").upper()
    if len(c) != 6:
        return "🔘"
    try:
        r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    except ValueError:
        return "🔘"
    if r > 180 and g < 100 and b < 100:
        return "🔴"
    if r < 100 and g > 160 and b < 120:
        return "🟢"
    if r > 160 and g < 120 and b > 160:
        return "🟣"
    if r > 200 and g > 180 and b < 80:
        return "🟡"
    if r > 200 and g > 110 and b < 70:
        return "🟠"
    if r < 100 and g < 160 and b > 180:
        return "🔵"
    if r > 220 and g > 220 and b > 220:
        return "⚪"
    return "🔴" if r > max(g, b) else ("🟢" if g > max(r, b) else "🔵")


def get_guild_themed_icon(bot, guild_id: int | None, key: str, accent_hex: str = "") -> str:
    """Non-blocking RAM-cache lookup for themed icon; never leaks cyan on custom colors."""
    if not guild_id and not accent_hex:
        return bot.brand.emoji(key, "")
    try:
        from utils.database import db
        hx = accent_hex.strip().lstrip("#").upper()
        if not hx and guild_id:
            gs = db._settings_cache.get(guild_id)
            hx = (gs.get("accent_color") or "").strip().lstrip("#").upper() if gs else ""
        if len(hx) == 6:
            cmap = getattr(bot, "_custom_theme_emojis", {}).get(hx, {})
            if key in cmap:
                return cmap[key]
            if key in ("eq_live", "loading", "knob"):
                return get_color_dot(hx)
    except Exception:
        pass
    return bot.brand.emoji(key, "")
