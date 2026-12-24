"""
Lyrics Cog v4.4 — Multi-Variant Studio Lyrics Fetcher & Live Synced Karaoke Stage
"""

import re
import asyncio
import urllib.parse
import aiohttp
import discord
from discord import ui
from discord.ext import commands

from utils.permissions import check_cooldown
from utils.player import MusicPlayer
from utils.config import get_guild_color, get_guild_themed_icon
from utils.player_ui import StudioCardLayout, b_ico, ui_ico

_LRCLIB_GET_URL = "https://lrclib.net/api/get"
_LRCLIB_SEARCH_URL = "https://lrclib.net/api/search"
_LYRIST_URL = "https://lyrist.vercel.app/api"
_OVH_URL = "https://api.lyrics.ovh/v1"
_PAGE_LIMIT = 1500
_REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=7)
_LRC_LINE_RE = re.compile(r"^\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)$")

_TITLE_NOISE_RE = re.compile(
    r"\(.*?(?:official|video|audio|lyric|remix|ver\.?|version|from\s+|prod\.?|feat\.?|ft\.?|hd|4k|live|explicit).*?\)|"
    r"\[.*?(?:official|video|audio|lyric|remix|ver\.?|version|from\s+|prod\.?|feat\.?|ft\.?|hd|4k|live|explicit).*?\]|"
    r"\b(?:official\s+)?(?:music\s+)?(?:full\s+)?(?:new\s+|latest\s+)?(?:lyric(?:al)?\s+)?(?:video|audio|song|mv|m/v|hd|4k|1080p|promo|teaser)\b|"
    r"\b(?:ft\.?|feat\.?)\s+.*$",
    re.IGNORECASE,
)

_TRAILING_JUNK_RE = re.compile(r"\s+(?:new|latest|official|full|promo|teaser|hd|4k)\s*$", re.IGNORECASE)

_ARTIST_NOISE_RE = re.compile(
    r"\b(?:music|official|vevo|records|studios?|entertainment|channel|topic|productions?|tv|films?|worldwide|global|india)\b",
    re.IGNORECASE,
)

_RECORD_LABELS = {
    "t-series", "tseries", "sony music", "sony", "zee music", "zee", "speed records",
    "yrf", "tips", "saregama", "desimusicfactory", "dmf", "white hill", "geet mp3",
    "jass records", "universal", "warner", "atlantic", "interscope", "republic",
    "columbia", "spinnin", "monstercat", "ncs", "vibe music", "7clouds", "sr music99",
}


def _sanitize_lyrics_query(title: str, artist: str) -> tuple[str, str, list[str]]:
    """Deep-clean title & artist and generate smart split-title variants (Movie - Song -> Song)."""
    t = MusicPlayer._clean_title(title or "")
    if " | " in t:
        t = t.split(" | ", 1)[0]
    t = _TITLE_NOISE_RE.sub("", t)
    t = _TRAILING_JUNK_RE.sub("", t)
    t = re.sub(r"[\-\|–—:]+$", "", t).strip()
    t = re.sub(r"\s+", " ", t).strip() or (title or "").strip()

    raw_a = MusicPlayer._clean_title(artist or "").split(",")[0].strip()
    is_label = any(lbl in raw_a.lower() for lbl in _RECORD_LABELS)
    a = "" if is_label else _ARTIST_NOISE_RE.sub("", raw_a)
    a = re.sub(r"[\-\|–—]+$", "", a).strip()
    a = re.sub(r"\s+", " ", a).strip()

    # Build ordered title variants (handles "Go Goa Gone - Babaji Ki Booti", "ANIMAL: Arjan Vailly", etc.)
    variants: list[str] = []
    def _add_v(v: str):
        v = _TRAILING_JUNK_RE.sub("", v.strip(" -–—:|")).strip()
        if len(v) >= 2 and v.lower() not in {x.lower() for x in variants}:
            variants.append(v)

    # If title has "Movie - Song" or "Movie: Song", prioritize right-hand side AND full title!
    for sep in (" - ", " – ", " — ", ": "):
        if sep in t:
            left, right = [p.strip() for p in t.split(sep, 1)]
            _add_v(right)  # e.g. "Babaji Ki Booti" / "Arjan Vailly"
            _add_v(left)   # in case "Song - Movie"
            break
    _add_v(t)

    return (variants[0] if variants else t), a, variants


def _parse_lrc_timestamps(synced_text: str) -> list[tuple[float, str]]:
    if not synced_text:
        return []
    parsed: list[tuple[float, str]] = []
    for raw in synced_text.splitlines():
        m = _LRC_LINE_RE.match(raw.strip())
        if not m:
            continue
        mins = int(m.group(1))
        secs = float(m.group(2))
        text = m.group(3).strip()
        if text:
            parsed.append((mins * 60.0 + secs, text))
    parsed.sort(key=lambda item: item[0])
    return parsed


class _LyrBtn(ui.Button):
    def __init__(self, cb, **kwargs):
        super().__init__(**kwargs)
        self._cb = cb

    async def callback(self, interaction: discord.Interaction):
        await self._cb(interaction, self)


class LyricsLayout(ui.LayoutView):
    """Components V2 Studio Lyrics Container with Live Time-Synced Karaoke Mode."""

    def __init__(
        self,
        brand,
        pages: list[str],
        title_label: str,
        synced_lines: list[tuple[float, str]] | None = None,
        player: MusicPlayer | None = None,
        track_url: str = "",
        source_name: str = "Lrclib",
        color: discord.Color | None = None,
        timeout: int = 240,
    ):
        super().__init__(timeout=timeout)
        self.brand = brand
        self.pages = pages
        self.title_label = title_label
        self.synced_lines = synced_lines or []
        self.player = player
        self.track_url = track_url
        self.source_name = source_name
        self.accent_color = color or brand.color
        self.current_page = 0
        self.live_mode = False
        self._live_task: asyncio.Task | None = None
        self.rebuild()

    def _can_live_sync(self) -> bool:
        return bool(
            self.synced_lines
            and self.player is not None
            and self.player.current is not None
            and self.player.current.webpage_url == self.track_url
        )

    def _build_body(self) -> tuple[str, str, str]:
        b = self.brand
        mic = b_ico(b, "lyrics", "🎤")
        eq_ico = (getattr(self.player, "guild_emojis", {}).get("eq_live") if self.player else "") or (get_guild_themed_icon(self.player.bot, self.player.guild_id, "eq_live") if self.player else "") or b_ico(b, "eq_live", "*")

        if self.live_mode and self._can_live_sync():
            pos = self.player.get_position() if self.player else 0.0
            active_idx = 0
            for idx, (ts, _txt) in enumerate(self.synced_lines):
                if ts <= pos + 0.35:
                    active_idx = idx
                else:
                    break

            start = max(0, active_idx - 2)
            end = min(len(self.synced_lines), active_idx + 5)
            viewport = []
            for idx in range(start, end):
                _ts, text = self.synced_lines[idx]
                if idx == active_idx:
                    viewport.append(f"\n> **▸ {text}**\n")
                elif idx < active_idx:
                    viewport.append(f"-# {text}")
                else:
                    viewport.append(f"> {text}")

            eq_bars = self.player.get_animated_eq() if self.player else "▁▃▆█▆▃▁"
            scrub = self.player.get_progress_bar() if self.player else ""
            header = f"{eq_ico}  {b.symbol} LIVE LYRICS • `{eq_bars}`"
            body = f"-# **{self.title_label[:80]}**\n\n" + "\n".join(viewport) + f"\n\n{scrub}"
            foot = f"Live Time-Synced ({self.source_name}) • {b.footer}"
            return header, body, foot

        quoted = "\n".join(
            f"> {line}" if line.strip() else ">"
            for line in self.pages[self.current_page].split("\n")
        )
        header = f"{mic}  {b.symbol} STUDIO LYRICS • {self.title_label[:64]}"
        hint = " • Click 'Live Sync' for Karaoke" if self._can_live_sync() else ""
        foot = f"Page {self.current_page + 1}/{len(self.pages)} • Source: {self.source_name}{hint} • {b.footer}"
        return header, quoted, foot

    def rebuild(self):
        self.clear_items()
        b = self.brand
        header, body, foot = self._build_body()
        can_sync = self._can_live_sync()

        row = ui.ActionRow(
            _LyrBtn(
                self._on_prev,
                emoji=ui_ico(b, "pg_prev", "◀️"),
                style=discord.ButtonStyle.secondary,
                disabled=(self.live_mode or self.current_page == 0),
            ),
            ui.Button(
                label="ON" if self.live_mode else f"{self.current_page + 1} / {len(self.pages)}",
                style=discord.ButtonStyle.secondary,
                disabled=True,
            ),
            _LyrBtn(
                self._on_next,
                emoji=ui_ico(b, "pg_next", "▶️"),
                style=discord.ButtonStyle.secondary,
                disabled=(self.live_mode or self.current_page >= len(self.pages) - 1),
            ),
            _LyrBtn(
                self._on_live,
                emoji=ui_ico(b, "lyrics", "🎤"),
                label=("Live" if self.live_mode else "Sync") if can_sync else "Static",
                style=(
                    discord.ButtonStyle.success
                    if self.live_mode
                    else (discord.ButtonStyle.primary if can_sync else discord.ButtonStyle.secondary)
                ),
                disabled=(not can_sync),
            ),
        )

        self.add_item(
            ui.Container(
                ui.TextDisplay(f"### {header}"),
                ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
                ui.TextDisplay(body[:3800]),
                ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
                row,
                ui.TextDisplay(f"-# {foot}"),
                accent_colour=self.accent_color,
            )
        )

    def _stop_live_task(self):
        if self._live_task and not self._live_task.done():
            self._live_task.cancel()
        self._live_task = None

    async def _live_loop(self, interaction: discord.Interaction):
        try:
            for _ in range(90):
                await asyncio.sleep(2.0)
                if not self.live_mode:
                    break
                if not self._can_live_sync():
                    self.live_mode = False
                    self.rebuild()
                    try:
                        await interaction.edit_original_response(view=self)
                    except discord.HTTPException:
                        pass
                    break
                if self.player.is_paused:
                    continue
                self.rebuild()
                try:
                    await interaction.edit_original_response(view=self)
                except discord.HTTPException:
                    break
        except asyncio.CancelledError:
            pass

    async def on_timeout(self):
        self.live_mode = False
        self._stop_live_task()

    async def _on_prev(self, interaction: discord.Interaction, _btn):
        self.live_mode = False
        self._stop_live_task()
        if self.current_page > 0:
            self.current_page -= 1
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction, _btn):
        self.live_mode = False
        self._stop_live_task()
        if self.current_page < len(self.pages) - 1:
            self.current_page += 1
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _on_live(self, interaction: discord.Interaction, _btn):
        if not self._can_live_sync():
            self.live_mode = False
            self._stop_live_task()
            self.rebuild()
            await interaction.response.edit_message(view=self)
            return

        self.live_mode = not self.live_mode
        self._stop_live_task()
        self.rebuild()
        await interaction.response.edit_message(view=self)
        if self.live_mode:
            self._live_task = asyncio.create_task(self._live_loop(interaction))


class LyricsCog(commands.Cog):
    """Multi-Variant Studio Lyrics Fetcher with Live Synced Karaoke."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def brand(self):
        return self.bot.brand

    async def open_lyrics_for_interaction(
        self, interaction: discord.Interaction, player: MusicPlayer
    ):
        b = self.brand
        if player.current is None:
            await interaction.response.send_message(
                view=StudioCardLayout(
                    b, f"{b.symbol} STUDIO ALERT", "Nothing is currently playing.", color=b.error_color
                ),
                ephemeral=True,
            )
            return

        track = player.current
        clean_title, clean_artist, variants = _sanitize_lyrics_query(track.title, track.artist)
        display_label = f"{clean_title} — {clean_artist}" if clean_artist else clean_title
        gid = interaction.guild.id if interaction.guild else None
        g_col = await get_guild_color(b, gid)
        load_ico = get_guild_themed_icon(self.bot, gid, "loading") or "🔍"

        await interaction.response.send_message(
            view=StudioCardLayout(
                b,
                f"{load_ico}  {b.symbol} RESOLVING STUDIO LYRICS",
                f"Searching synced lyrics for **{display_label[:75]}**...",
            color=g_col,
            ),
            ephemeral=True,
        )

        plain_text, synced_lines, source_name = await self._resolve_lyrics(
            clean_title, clean_artist, variants, track.duration or 0
        )
        if not plain_text:
            await interaction.edit_original_response(
                view=StudioCardLayout(
                    b,
                    f"{b_ico(b, 'lyrics', '🎤')}  {b.symbol} LYRICS UNAVAILABLE",
                    f"No lyrics found for **{display_label[:80]}**.\n"
                    "-# Tip: Try `/lyrics Artist - Song Title` for manual lookup.",
            color=g_col,
                )
            )
            return

        pages = self._paginate(plain_text)
        layout = LyricsLayout(
            b,
            pages,
            display_label,
            synced_lines=synced_lines,
            player=player,
            track_url=track.webpage_url,
            source_name=source_name,
            color=g_col,
        )
        await interaction.edit_original_response(view=layout)

    @commands.hybrid_command(name="lyrics", aliases=["lyric", "lyr"])
    @discord.app_commands.describe(
        query="Optional song name (leave empty for the currently playing song)"
    )
    async def lyrics(self, ctx: commands.Context, *, query: str = None):
        """View lyrics & live synced karaoke for the current song."""
        await ctx.defer(ephemeral=True)
        ok_cd, rem = check_cooldown("lyrics", ctx.author.id, 3.0)
        if not ok_cd:
            return await self._send_error(ctx, f"Please wait `{rem}s` before searching lyrics again.")
        b = self.brand
        active_player: MusicPlayer | None = None
        active_track_url = ""

        if query is None:
            if not ctx.guild:
                await self._send_error(ctx, "Provide a song name when using `/lyrics` in DMs.")
                return
            player = getattr(self.bot, "_players", {}).get(ctx.guild.id)
            if player is None or player.current is None:
                await self._send_error(ctx, "Nothing is currently playing.")
                return
            track = player.current
            active_player = player
            active_track_url = track.webpage_url
            clean_title, clean_artist, variants = _sanitize_lyrics_query(track.title, track.artist)
            display_label = f"{clean_title} — {clean_artist}" if clean_artist else clean_title
            duration = track.duration or 0
        else:
            raw_q = query.strip()
            display_label = raw_q
            duration = 0
            if " - " in raw_q:
                raw_a, raw_t = [p.strip() for p in raw_q.split(" - ", 1)]
                clean_title, clean_artist, variants = _sanitize_lyrics_query(raw_t, raw_a)
            else:
                clean_title, clean_artist, variants = _sanitize_lyrics_query(raw_q, "")

        gid = ctx.guild.id if ctx.guild else None
        g_col = await get_guild_color(b, gid)
        load_ico = get_guild_themed_icon(self.bot, gid, "loading") or "🔍"
        searching_layout = StudioCardLayout(
            b,
            f"{load_ico}  {b.symbol} RESOLVING STUDIO LYRICS",
            f"Searching synced lyrics for **{display_label[:75]}**...",
            color=g_col,
        )
        if ctx.interaction:
            searching_msg = await ctx.send(view=searching_layout, ephemeral=True)
        else:
            searching_msg = await ctx.send(view=searching_layout, delete_after=60)

        plain_text, synced_lines, source_name = await self._resolve_lyrics(
            clean_title, clean_artist, variants, duration
        )

        if not plain_text:
            await searching_msg.edit(
                view=StudioCardLayout(
                    b,
                    f"{b_ico(b, 'lyrics', '🎤')}  {b.symbol} LYRICS UNAVAILABLE",
                    f"No lyrics found for **{display_label[:80]}**.\n"
                    "-# Tip: Try `/lyrics Artist - Song Title` for manual lookup.",
            color=g_col,
                )
            )
            return

        pages = self._paginate(plain_text)
        layout = LyricsLayout(
            b,
            pages,
            display_label,
            synced_lines=synced_lines,
            player=active_player,
            track_url=active_track_url,
            source_name=source_name,
            color=g_col,
        )
        await searching_msg.edit(view=layout)

    async def _resolve_lyrics(
        self, title: str, artist: str, variants: list[str], duration: float
    ) -> tuple[str | None, list[tuple[float, str]], str]:
        session = getattr(self.bot, "session", None)
        if session and not session.closed:
            return await self._fetch_cascade(session, title, artist, variants, duration)
        async with aiohttp.ClientSession(timeout=_REQUEST_TIMEOUT) as tmp:
            return await self._fetch_cascade(tmp, title, artist, variants, duration)

    async def _fetch_cascade(
        self,
        session: aiohttp.ClientSession,
        title: str,
        artist: str,
        variants: list[str],
        duration: float,
    ) -> tuple[str | None, list[tuple[float, str]], str]:
        # Engine 1: Lrclib Exact (/api/get)
        if title and artist:
            params = {"track_name": title, "artist_name": artist}
            if duration:
                params["duration"] = int(duration)
            try:
                async with session.get(
                    _LRCLIB_GET_URL, params=params, timeout=_REQUEST_TIMEOUT
                ) as resp:
                    if resp.status == 200:
                        plain, synced = self._extract_lrclib(await resp.json())
                        if plain:
                            return plain, synced, "Lrclib"
            except Exception:
                pass

        # Engine 2: Lrclib Multi-Variant Smart Search (tries split Movie/Song titles!)
        search_queries: list[str] = []
        for v in variants:
            if artist:
                search_queries.append(f"{v} {artist}")
            search_queries.append(v)

        seen_q = set()
        for sq in search_queries:
            sq_l = sq.strip().lower()
            if not sq_l or sq_l in seen_q:
                continue
            seen_q.add(sq_l)
            try:
                url = f"{_LRCLIB_SEARCH_URL}?q={urllib.parse.quote(sq)}"
                async with session.get(url, timeout=_REQUEST_TIMEOUT) as resp:
                    if resp.status == 200:
                        items = await resp.json()
                        if isinstance(items, list) and items:
                            def _lrc_score(it):
                                s = 50 if it.get("syncedLyrics") else 0
                                d = it.get("duration") or 0
                                if duration and d:
                                    delta = abs(float(d) - float(duration))
                                    s += max(-40, 40 - delta)
                                return s
                            ranked = sorted(items[:8], key=_lrc_score, reverse=True)
                            for item in ranked[:4]:
                                plain, synced = self._extract_lrclib(item)
                                if plain:
                                    return plain, synced, "Lrclib"
            except Exception:
                pass

        # Engine 3: Lyrist API (Musixmatch / Genius mirror)
        for v in variants[:2]:
            try:
                ep = (
                    f"{_LYRIST_URL}/{urllib.parse.quote(v)}/{urllib.parse.quote(artist)}"
                    if artist
                    else f"{_LYRIST_URL}/{urllib.parse.quote(v)}"
                )
                async with session.get(ep, timeout=_REQUEST_TIMEOUT) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        txt = (data or {}).get("lyrics", "")
                        if txt and txt.strip():
                            return txt.strip(), [], "Lyrist"
            except Exception:
                pass

        # Engine 4: Lyrics.ovh Fallback
        if artist:
            for v in variants[:2]:
                try:
                    ovh_ep = f"{_OVH_URL}/{urllib.parse.quote(artist)}/{urllib.parse.quote(v)}"
                    async with session.get(ovh_ep, timeout=_REQUEST_TIMEOUT) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            plain = (data or {}).get("lyrics", "").strip()
                            if plain:
                                return plain, [], "Lyrics.ovh"
                except Exception:
                    pass

        return None, [], ""

    @staticmethod
    def _extract_lrclib(data: dict) -> tuple[str | None, list[tuple[float, str]]]:
        if not isinstance(data, dict):
            return None, []
        synced_lines = _parse_lrc_timestamps(data.get("syncedLyrics") or "")
        plain_raw = (data.get("plainLyrics") or "").strip()
        if plain_raw:
            return plain_raw, synced_lines
        if synced_lines:
            return "\n".join(text for _ts, text in synced_lines), synced_lines
        return None, []

    @staticmethod
    def _paginate(text: str) -> list[str]:
        pages = []
        current = ""
        for line in text.split("\n"):
            if len(current) + len(line) + 1 > _PAGE_LIMIT:
                if current:
                    pages.append(current.rstrip())
                current = line + "\n"
            else:
                current += line + "\n"
        if current.strip():
            pages.append(current.rstrip())
        return pages

    async def _send_error(self, ctx: commands.Context, message: str):
        layout = StudioCardLayout(
            self.brand,
            f"{self.brand.symbol} STUDIO ALERT",
            message,
            color=self.brand.error_color,
        )
        if ctx.interaction:
            await ctx.send(view=layout, ephemeral=True)
        else:
            await ctx.send(view=layout, delete_after=4)


async def setup(bot):
    await bot.add_cog(LyricsCog(bot))
