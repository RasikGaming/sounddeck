"""
Music Player v4.3 — Clean, Exception-Safe Autoplay, Live Deck & DSP Engine
"""

import os
import re
import time
import random
import asyncio
import traceback
import discord

from utils.database import db
from utils.audio_source import AudioSourceManager, Track, get_dsp_info, _LYRIC_REUPLOAD_CHANNELS

IDLE_TIMEOUT_SECONDS = int(os.environ.get("IDLE_TIMEOUT", 180))
MAX_HISTORY = 25

_EQ_FRAMES = (
    "▁▃▆█▆▃▁",
    "▃▆█▃▁▆▃",
    "▆█▃▁▃█▆",
    "█▃▁▆█▃▁",
)
_LIVE_DOTS = ("◉", "◎")

_COMPILATION_RE = re.compile(
    r"\b(?:top\s*\d+|jukebox|non\s*stop|mashup|megamix|full\s*album|"
    r"best\s*of|hits?\s*songs?|back\s*to\s*back|playlist|collection|medley|mixtape)\b",
    re.IGNORECASE,
)


class MusicPlayer:
    """Per-guild studio music player with DSP mastering, live EQ animation & async logging."""

    def __init__(self, bot, guild_id: int):
        self.bot = bot
        self.guild_id = guild_id
        self.source_manager = AudioSourceManager()
        self.queue: list[Track] = []
        self.current: Track | None = None
        self.is_paused = False
        self.auto_paused = False
        self._auto_pause_user_ids: set[int] = set()
        self._volume = 1.0
        self.dsp_mode = "studio"
        self.guild_accent_color: discord.Color | None = None
        self.guild_banner_path: str = ""
        self.guild_accent_hex: str = ""
        self.guild_emojis: dict[str, str] = {}
        self.always_on_247: bool = False
        self.sponsorblock_enabled: bool = True
        self._defaults_applied: bool = False
        self._anim_tick = 0

        self._idle_timeout: int = IDLE_TIMEOUT_SECONDS
        self._empty_since: float | None = None
        self._idle_since: float | None = None
        self._orphaned_since: float | None = None
        self._disconnecting: bool = False
        self._idle_task: asyncio.Task | None = None
        self._progress_task: asyncio.Task | None = None
        self._prefetch_task: asyncio.Task | None = None
        self._last_activity = time.time()
        self._last_ui_interaction = 0.0
        self.autoplay = False
        self.loop_mode = "off"
        self.history: list[Track] = []
        self.controller_message: discord.Message | None = None
        self.controller_channel: int | None = None
        self._controller_ctx = None
        self._controller_lock = asyncio.Lock()
        self.empty_channel_timer: asyncio.Task | None = None
        self._last_sticky_repost = 0.0

        self._restarting = False
        self._starting_playback = False
        self._suppress_after = False
        self._skipping = False
        self._retry_count = 0
        self._seeked_while_paused = False
        self.start_time: float | None = None
        self.pause_time: float | None = None
        self.pause_timestamp: float | None = None
        self.elapsed_offset = 0.0

    @property
    def brand(self):
        return getattr(self.bot, "brand", None)

    @property
    def volume(self) -> float:
        return self._volume

    @volume.setter
    def volume(self, value: float):
        self._volume = max(0.0, min(value, 2.5))

    def _get_voice_client(self) -> discord.VoiceClient | None:
        guild = self.bot.get_guild(self.guild_id)
        if guild:
            return guild.voice_client
        return None

    @staticmethod
    def _vc_is_playing(vc) -> bool:
        return bool(vc is not None and vc.is_playing())

    @staticmethod
    def _vc_is_paused(vc) -> bool:
        return bool(vc is not None and vc.is_paused())

    async def _vc_stop(self, vc):
        if vc is not None:
            vc.stop()

    def is_playing(self) -> bool:
        vc = self._get_voice_client()
        return vc is not None and vc.is_playing() and not vc.is_paused()

    def is_actively_running(self) -> bool:
        return self.is_playing() or self.is_paused or self._starting_playback

    def get_dsp_label(self) -> str:
        name, _, _, _ = get_dsp_info(self.dsp_mode)
        return name

    def get_speed_multiplier(self) -> float:
        _, _, speed, _ = get_dsp_info(self.dsp_mode)
        return speed

    def get_animated_eq(self) -> str:
        if self.is_paused or not self.is_playing():
            return "▁▁▁▁▁▁▁"
        return _EQ_FRAMES[self._anim_tick % len(_EQ_FRAMES)]

    def get_live_dot(self) -> str:
        if self.is_paused:
            return "◌"
        return _LIVE_DOTS[self._anim_tick % len(_LIVE_DOTS)]

    async def apply_guild_settings(self, force: bool = False):
        """Load non-color server settings (global bot color lives on self.brand.color)."""
        gs = await db.get_guild_settings(self.guild_id)
        self.guild_accent_color = None
        self.guild_accent_hex = ""
        self.guild_banner_path = ""
        self.guild_emojis = {}
        self.always_on_247 = bool(gs.get("always_on_247", False))
        self.sponsorblock_enabled = bool(gs.get("sponsorblock", True))
        self._idle_timeout = max(30, int(gs.get("idle_timeout") or IDLE_TIMEOUT_SECONDS))
        if force or not self._defaults_applied:
            self._volume = max(0.0, min(float(gs.get("default_volume", 100)) / 100.0, 2.5))
            d_dsp = gs.get("default_dsp", "studio")
            self.dsp_mode = d_dsp if d_dsp else "studio"
            self._defaults_applied = True

    async def set_dsp(self, mode: str) -> tuple[str, str]:
        name, spec, _, _ = get_dsp_info(mode)
        current_pos = self.get_position()
        self.dsp_mode = mode
        if self.current is not None:
            if self.is_paused:
                self.elapsed_offset = current_pos
                self._seeked_while_paused = True
            else:
                self.seek(current_pos)
        return name, spec

    async def connect(self, channel: discord.VoiceChannel):
        vc = self._get_voice_client()
        if vc is not None and not vc.is_connected():
            try:
                await asyncio.wait_for(vc.disconnect(force=True), timeout=5.0)
            except Exception:
                pass
            vc = None

        if vc is None:
            last_exc = None
            for attempt in range(2):
                try:
                    vc = await channel.connect(self_deaf=True, timeout=15.0 if attempt == 0 else 20.0)
                    last_exc = None
                    break
                except (TimeoutError, asyncio.TimeoutError, discord.ClientException) as exc:
                    last_exc = exc
                    print(f"[voice] Guild {self.guild_id}: connect attempt {attempt + 1} failed ({type(exc).__name__}: {exc})", flush=True)
                    stale = self._get_voice_client()
                    if stale is not None:
                        try:
                            await asyncio.wait_for(stale.disconnect(force=True), timeout=5.0)
                        except Exception:
                            pass
                    if attempt == 0:
                        await asyncio.sleep(1.0)
            if last_exc is not None or vc is None:
                raise last_exc or TimeoutError("Voice connection timed out")
        elif vc.channel != channel:
            await vc.move_to(channel)

        for _ in range(60):
            if vc.is_connected():
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.4)
        self._empty_since = None
        self._idle_since = None
        self._orphaned_since = None
        self._last_activity = time.time()

    async def move_to(self, new_channel: discord.VoiceChannel) -> str:
        """Connect or seamlessly move to new_channel, preserving playback & VC status."""
        vc = self._get_voice_client()
        old_channel = vc.channel if (vc and getattr(vc, "channel", None)) else None

        cur_task = asyncio.current_task()
        if self.empty_channel_timer and self.empty_channel_timer is not cur_task and not self.empty_channel_timer.done():
            self.empty_channel_timer.cancel()
        self.empty_channel_timer = None
        self._empty_since = None
        self._orphaned_since = None

        if vc is not None and not vc.is_connected():
            try:
                await vc.disconnect(force=True)
            except Exception:
                pass
            vc = None
            old_channel = None

        if vc is None:
            await self.connect(new_channel)
            action = "joined"
        elif old_channel and old_channel.id == new_channel.id:
            return "already_here"
        else:
            if old_channel:
                try:
                    await old_channel.edit(status=None)
                except Exception:
                    pass
            await vc.move_to(new_channel)
            for _ in range(40):
                if vc.is_connected():
                    break
                await asyncio.sleep(0.1)
            await asyncio.sleep(0.4)
            action = "moved"

        self._last_activity = time.time()

        if self.current is not None:
            if self.is_paused and getattr(self, "auto_paused", False):
                await self.resume()
            elif not self.is_paused:
                vc = self._get_voice_client()
                if vc and vc.is_connected() and not vc.is_playing() and not vc.is_paused():
                    self.elapsed_offset = self.get_position()
                    await self._start_playback(self.current, log_play=False)
            asyncio.create_task(self._push_vc_status_reliably(self.current, paused=self.is_paused))
            asyncio.create_task(self._sync_global_presence())

        return action

    async def _cleanup_controller(self):
        self._cancel_progress_task()
        msg = self.controller_message
        self.controller_message = None
        self.controller_channel = None
        if msg is not None:
            try:
                await asyncio.wait_for(msg.delete(), timeout=5.0)
            except (discord.HTTPException, asyncio.TimeoutError):
                pass

    async def _sync_global_presence(self):
        active_track = None
        if self.current:
            active_track = self.current
        else:
            for p in getattr(self.bot, "_players", {}).values():
                if p.current is not None:
                    active_track = p.current
                    break

        sym = self.brand.symbol if self.brand else "✦"
        idle_raw = self.brand.idle_status if self.brand else f"{sym} Studio Sound • SoundDeck"
        idle_status = idle_raw.replace("🎶", sym)
        stream_url = self.brand.stream_url if self.brand else "https://www.twitch.tv/discord"

        if active_track:
            if self.current == active_track and self.is_paused:
                status_name = f"◌ Paused • {self._clean_status_title(active_track.title)[:34]}"
            else:
                status_name = self.format_presence_status(active_track.title, active_track.artist, icon=sym)
        else:
            status_name = idle_status
        try:
            await self.bot.change_presence(
                activity=discord.Streaming(
                    name=status_name,
                    url=stream_url,
                )
            )
        except Exception:
            pass

    def _schedule_track_log(self, track: Track):
        if track is None:
            return
        user_id = track.requester.id if getattr(track, "requester", None) else 0
        user_name = (
            track.requester.display_name
            if getattr(track, "requester", None)
            else "Autoplay"
        )
        clean_title = self._clean_title(track.title) or track.title
        clean_artist = self._clean_title(track.artist) or track.artist
        url = track.webpage_url or track.source_url or ""
        duration = float(track.duration or 0.0)
        bot_name = self.brand.name if self.brand else "SOUNDDECK"
        asyncio.create_task(
            db.log_play(
                self.guild_id,
                user_id,
                user_name,
                clean_title,
                clean_artist,
                url,
                duration,
                bot_name,
                self.format_time(duration),
            )
        )

    def _start_progress_task(self):
        self._cancel_progress_task()
        self._progress_task = asyncio.create_task(self._progress_loop())

    def _cancel_progress_task(self):
        if self._progress_task and not self._progress_task.done():
            self._progress_task.cancel()
        self._progress_task = None

    def _cancel_prefetch_task(self):
        if self._prefetch_task and not self._prefetch_task.done():
            self._prefetch_task.cancel()
        self._prefetch_task = None

    async def _prefetch_next_subprocess(self):
        try:
            await asyncio.sleep(12.0)
            if not self.queue:
                return
            nxt = self.queue[0]
            if not nxt or (nxt.stream_url and os.path.isfile(nxt.stream_url)):
                return
            from uni_music_links import is_native_audio_url as is_native_ytdlp_url
            d_url = nxt.webpage_url if (nxt.webpage_url and is_native_ytdlp_url(nxt.webpage_url)) else ""
            match = await self.source_manager.prefetch_to_ram_subprocess(
                nxt.artist, nxt.title, (nxt.duration or 0) * 1000, direct_url=d_url
            )
            if match and match.get("stream_url"):
                nxt.stream_url = match["stream_url"]
                nxt.user_agent = match.get("user_agent", "")
                if match.get("thumbnail"):
                    nxt.thumbnail = match["thumbnail"]
                if match.get("webpage_url"):
                    nxt.webpage_url = match["webpage_url"]
                if not nxt.duration and match.get("duration"):
                    nxt.duration = match["duration"]
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def _progress_loop(self):
        try:
            while True:
                await asyncio.sleep(2.5)
                if self.current is None:
                    break
                if self.is_paused or not self.is_playing():
                    continue
                if time.time() - getattr(self, "_last_ui_interaction", 0.0) < 2.2:
                    continue
                if not self.controller_message or not self._controller_ctx:
                    continue
                music_cog = self.bot.get_cog("MusicCog")
                if not music_cog:
                    continue
                self._anim_tick += 1
                await music_cog._refresh_controller_tick(self)
        except asyncio.CancelledError:
            pass

    async def disconnect(self, reason: str = "unspecified"):
        if getattr(self, "_disconnecting", False):
            return
        self._disconnecting = True
        cur_task = asyncio.current_task()
        try:
            vc_dbg = self._get_voice_client()
            print(
                f"[disconnect] Guild {self.guild_id}: reason={reason} "
                f"had_vc={vc_dbg is not None} had_msg={self.controller_message is not None} "
                f"has_current={self.current is not None}",
                flush=True,
            )
            self._cancel_progress_task()
            self._cancel_prefetch_task()
            if (
                self.empty_channel_timer
                and self.empty_channel_timer is not cur_task
                and not self.empty_channel_timer.done()
            ):
                self.empty_channel_timer.cancel()
            self.empty_channel_timer = None
            sleep_t = getattr(self, "_sleep_task", None)
            if sleep_t and sleep_t is not cur_task and not sleep_t.done():
                sleep_t.cancel()
            self._sleep_task = None
            self._skipping = True
            vc = self._get_voice_client()
            if vc:
                chan = getattr(vc, "channel", None)
                if chan is not None:
                    try:
                        await asyncio.wait_for(chan.edit(status=None), timeout=5.0)
                    except Exception:
                        pass
                try:
                    await asyncio.wait_for(vc.disconnect(force=True), timeout=5.0)
                except TypeError:
                    try:
                        await asyncio.wait_for(vc.disconnect(), timeout=5.0)
                    except Exception:
                        pass
                except Exception:
                    pass
            await self._cleanup_controller()
            self.queue.clear()
            self.current = None
            self.is_paused = False
            self.auto_paused = False
            self._auto_pause_user_ids = set()
            self._starting_playback = False
            self._restarting = False
            self._suppress_after = False
            self._seeked_while_paused = False
            self._retry_count = 0
            self.autoplay = False
            self.elapsed_offset = 0.0
            self.start_time = None
            self.pause_time = None
            self.pause_timestamp = None
            self._empty_since = None
            self._idle_since = None
            self._orphaned_since = None
            if self._idle_task is not cur_task:
                self._cancel_idle_task()
            else:
                self._idle_task = None
            await self._sync_global_presence()
            if os.environ.get("BOT_MODE", "single").strip().lower() == "public":
                getattr(self.bot, "_players", {}).pop(self.guild_id, None)
        finally:
            self._disconnecting = False

    async def add_track(self, track: Track):
        self.queue.append(track)
        self._last_activity = time.time()
        if not self.is_playing() and not self.is_paused and not self._starting_playback:
            self.current = None
            await self.play_next()
        elif len(self.queue) == 1:
            self._cancel_prefetch_task()
            self._prefetch_task = asyncio.create_task(self._prefetch_next_subprocess())

    def enqueue_many(self, tracks: list[Track]):
        self.queue.extend(tracks)
        self._last_activity = time.time()

    @staticmethod
    def _core_title(t_str: str) -> str:
        base = re.sub(r"\(.*?\)|\[.*?\]", "", MusicPlayer._clean_title(t_str)).lower()
        return re.sub(r"[^a-z0-9]+", " ", base).strip()

    async def play_next(self):
        finished = self.current
        if finished is not None:
            self.history.append(finished)
            if len(self.history) > MAX_HISTORY:
                self.history.pop(0)

            if self.loop_mode == "track":
                self.queue.insert(0, finished)
            elif self.loop_mode == "queue":
                self.queue.append(finished)

        while len(self.queue) > 0:
            track = self.queue.pop(0)
            self.current = track
            self.is_paused = False
            self.auto_paused = False
            self._auto_pause_user_ids = set()
            self._skipping = False
            self._retry_count = 0
            self._seeked_while_paused = False
            self.elapsed_offset = 0.0
            ok = await self._start_playback(track, log_play=True, fallback_on_fail=False)
            if ok:
                return

        self.current = None
        self._cancel_progress_task()
        self._cancel_prefetch_task()

        vc_ap = self._get_voice_client()
        if finished and self.autoplay and vc_ap is not None and vc_ap.is_connected():
            recent_urls = {t.webpage_url for t in self.history if t.webpage_url}
            if finished.webpage_url:
                recent_urls.add(finished.webpage_url)
            recent_cores = {self._core_title(t.title) for t in self.history}
            recent_cores.add(self._core_title(finished.title))
            lead_artist = self.source_manager._clean_artist_label(finished.artist).lower()

            entries = await self.source_manager.get_autoplay_candidates(
                finished.webpage_url, finished.title, finished.artist
            )
            if entries:
                pool_ordered = []
                for entry in entries:
                    raw_t = entry.get("title", "")
                    uploader_l = (entry.get("uploader") or entry.get("channel") or "").lower()
                    dur_s = entry.get("duration") or 0
                    if dur_s and (dur_s < 60 or dur_s > 480):
                        continue
                    if _COMPILATION_RE.search(raw_t) or self.source_manager._has_unwanted_spinoff(raw_t, ""):
                        continue
                    if any(k in uploader_l for k in _LYRIC_REUPLOAD_CHANNELS):
                        continue
                    vid_id = entry.get("id", "")
                    raw_url = (
                        entry.get("url")
                        if (entry.get("url") or "").startswith("http")
                        else (f"https://www.youtube.com/watch?v={vid_id}" if vid_id else "")
                    )
                    clean_t, clean_a = self.source_manager._parse_title_and_artist(entry)
                    cand_artist_l = clean_a.lower()
                    if not cand_artist_l or cand_artist_l == "unknown artist":
                        continue
                    cand_core = self._core_title(clean_t)
                    if not cand_core or (raw_url and raw_url in recent_urls):
                        continue
                    if any(rc and len(rc) >= 3 and len(cand_core) >= 3 and (rc in cand_core or cand_core in rc) for rc in recent_cores):
                        continue
                    artist_tok = cand_artist_l.split()[0] if cand_artist_l.split() else ""
                    is_trusted_yt = bool(
                        raw_url
                        and (
                            uploader_l.endswith("- topic")
                            or ("vevo" in uploader_l and len(artist_tok) >= 3 and artist_tok in uploader_l)
                            or uploader_l.strip() == cand_artist_l
                        )
                    )
                    w_url = raw_url if is_trusted_yt else ""
                    is_same = bool(lead_artist and (lead_artist in cand_artist_l or cand_artist_l in lead_artist))
                    is_remix = ("remix" in raw_t.lower() and "remix" not in (finished.title or "").lower())
                    pool_ordered.append(((0 if not is_same else 2) + (1 if is_remix else 0), entry, w_url, raw_url, clean_t, clean_a))

                pool_ordered.sort(key=lambda x: x[0])
                for _prio, entry, w_url, raw_url, clean_t, clean_a in pool_ordered[:6]:
                    vc_chk = self._get_voice_client()
                    if vc_chk is None or not vc_chk.is_connected():
                        print(f"[autoplay] Guild {self.guild_id}: voice disconnected, aborting autoplay.", flush=True)
                        break
                    track = Track(
                        title=clean_t,
                        artist=clean_a,
                        duration=entry.get("duration") or 0,
                        stream_url="",
                        webpage_url=w_url,
                        source_url=raw_url or w_url,
                        requester=(
                            self._controller_ctx.author
                            if self._controller_ctx
                            else None
                        ),
                        provider="Autoplay",
                        thumbnail=entry.get("thumbnail")
                        or ((entry.get("thumbnails") or [{}])[-1].get("url", "")),
                    )
                    self.current = track
                    self.is_paused = False
                    self.auto_paused = False
                    self._auto_pause_user_ids = set()
                    self._skipping = False
                    self._retry_count = 0
                    self._seeked_while_paused = False
                    self.elapsed_offset = 0.0
                    ok = await self._start_playback(track, log_play=True, fallback_on_fail=False)
                    if ok:
                        return
                    print(f"[autoplay] Candidate '{clean_t}' failed to start, trying next...", flush=True)

        self.current = None
        self.autoplay = False
        self._last_activity = time.time()
        self._idle_since = self._last_activity
        vc = self._get_voice_client()
        if vc and getattr(vc, "channel", None):
            try:
                await asyncio.wait_for(vc.channel.edit(status=None), timeout=5.0)
            except Exception:
                pass
        await self._sync_global_presence()
        self._cancel_idle_task()
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = asyncio.create_task(self._idle_check())
        self.bot.dispatch("queue_finished", self)

    @staticmethod
    def _clean_title(text: str) -> str:
        if not text:
            return ""
        pattern = (
            r"\(Official.*?\)|\[Official.*?\]|\(Lyrics.*?\)|\[Lyrics.*?\]|"
            r"\(Audio.*?\)|\[Audio.*?\]|\(Visualizer.*?\)|\[Visualizer.*?\]|"
            r"\(Music Video\)|\[Music Video\]|// VALORANT.*|- Topic"
        )
        cleaned = re.sub(pattern, "", text, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned

    @staticmethod
    def _clean_status_title(text: str) -> str:
        cleaned = MusicPlayer._clean_title(text)
        cleaned = re.sub(
            r"\s+(?:(?:official|full|original|hd|4k)\s+)*(?:music\s+)?(?:lyric(?:al)?\s+)?(?:video|audio|song|mv|m/v)\s*$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        return re.sub(r"\s+", " ", cleaned).strip(" -|•") or cleaned

    @staticmethod
    def _clean_status_artist(text: str) -> str:
        cleaned = MusicPlayer._clean_title(text)
        if len(cleaned) > 22 and "," in cleaned:
            cleaned = cleaned.split(",")[0].strip()
        cleaned = re.sub(
            r"\b(?:music|official|vevo|records|studios?|entertainment|channel)\b",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )
        return re.sub(r"\s+", " ", cleaned).strip(" -|•") or cleaned

    @staticmethod
    def format_presence_status(title: str, artist: str, icon: str = "✦") -> str:
        ct = MusicPlayer._clean_status_title(title)
        ca = MusicPlayer._clean_status_artist(artist)
        return f"{icon} {ct[:30]} • {ca[:20]}"

    @staticmethod
    def format_vc_status(title: str, artist: str, icon: str = "✦") -> str:
        ct = MusicPlayer._clean_status_title(title)
        ca = MusicPlayer._clean_status_artist(artist)
        return f"{icon} {ct[:32]} • {ca[:22]}"

    @staticmethod
    def format_time(seconds: float) -> str:
        total = max(0, int(seconds))
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        if h > 0:
            return f"{h}:{m:02d}:{s:02d}"
        return f"{m:02d}:{s:02d}"

    def get_progress_bar(self, length: int = 7) -> str:
        fill_char = self.brand.bar_fill if self.brand else "━"
        empty_char = self.brand.bar_empty if self.brand else "─"
        gk = getattr(self, "guild_emojis", {}).get("knob", "")
        knob_key = "knob_mono" if getattr(self, "guild_accent_color", None) is not None else "knob"
        custom_knob = gk or ((self.brand.emoji(knob_key, "") or self.brand.emoji("knob", "")) if (self.brand and hasattr(self.brand, "emoji")) else "")
        knob_char = custom_knob or (self.brand.bar_knob if self.brand else "🔘")
        if self.brand and hasattr(self.brand, "emoji"):
            state_icon = self.brand.emoji("pause", "⏸️") if self.is_paused else self.brand.emoji("play", "▶️")
        else:
            state_icon = "⏸️" if self.is_paused else "▶️"

        if self.current is None or not self.current.duration:
            return f"{state_icon} `00:00` {fill_char * length} `LIVE`"
        dur = float(self.current.duration)
        cur = min(dur, max(0.0, self.get_position()))
        ratio = min(1.0, max(0.0, cur / dur)) if dur > 0 else 0.0
        filled = int(ratio * length)
        bar = (fill_char * filled) + knob_char + (empty_char * max(0, length - filled))
        return (
            f"{state_icon} `{MusicPlayer.format_time(cur)}` {bar} "
            f"`{MusicPlayer.format_time(dur)}`"
        )

    async def _push_vc_status_reliably(self, track: Track, paused: bool = False):
        sym = self.brand.symbol if self.brand else "✦"
        eq_ico = self.brand.emoji("eq_live", sym) if (self.brand and hasattr(self.brand, "emoji")) else sym
        if paused:
            status_text = f"◌ Paused • {MusicPlayer._clean_status_title(track.title)[:34]}"
        else:
            status_text = MusicPlayer.format_vc_status(track.title, track.artist, icon=eq_ico)
        for _ in range(3):
            if self.current != track or self.is_paused != paused:
                return
            vc = self._get_voice_client()
            if vc and getattr(vc, "channel", None):
                try:
                    await vc.channel.edit(status=status_text)
                    return
                except Exception:
                    await asyncio.sleep(5)
            else:
                return

    async def _start_playback(self, track: Track, log_play: bool = False, fallback_on_fail: bool = True) -> bool:
        self._starting_playback = True
        try:
            need_resolve = not track.stream_url or (
                track.stream_url.startswith("/") and not os.path.isfile(track.stream_url)
            )
            if need_resolve:
                from uni_music_links import is_native_audio_url as is_native_ytdlp_url
                if track.webpage_url and is_native_ytdlp_url(track.webpage_url):
                    match = await self.source_manager._download_target(
                        track.webpage_url, track.webpage_url.lower()
                    )
                else:
                    match = await self.source_manager.find_best_match(
                        track.artist,
                        track.title,
                        (track.duration or 0) * 1000,
                        bypass_cache=(self._retry_count > 0),
                    )
                if match and match.get("stream_url"):
                    track.stream_url = match["stream_url"]
                    track.user_agent = match.get("user_agent", "")
                    if match.get("thumbnail"):
                        track.thumbnail = match["thumbnail"]
                    if match.get("webpage_url"):
                        track.webpage_url = match["webpage_url"]
                    if not track.duration and match.get("duration"):
                        track.duration = match["duration"]
                else:
                    print(f"[player] Guild {self.guild_id}: no stream_url for '{track.artist} - {track.title}' (match={bool(match)}, url={track.webpage_url})", flush=True)
                    self._starting_playback = False
                    if fallback_on_fail:
                        await self.play_next()
                    return False

            vc = self._get_voice_client()
            if vc is None or not vc.is_connected():
                print(f"[player] Guild {self.guild_id}: vc missing/disconnected before play for '{track.title}'", flush=True)
                self.current = None
                self._cancel_progress_task()
                return False

            source = self.source_manager.create_audio_source(
                track.stream_url,
                self._volume,
                seek_to=self.elapsed_offset,
                user_agent=getattr(track, "user_agent", None),
                dsp_mode=self.dsp_mode,
            )
            if hasattr(source, "wait_until_ready"):
                await source.wait_until_ready()

            if hasattr(source, "has_audio") and not source.has_audio():
                source.cleanup()
                match = await self.source_manager.find_best_match(
                    track.artist, track.title, (track.duration or 0) * 1000, bypass_cache=True
                )
                if match and match.get("stream_url"):
                    track.stream_url = match["stream_url"]
                    track.user_agent = match.get("user_agent", "")
                    source = self.source_manager.create_audio_source(
                        track.stream_url,
                        self._volume,
                        seek_to=self.elapsed_offset,
                        user_agent=track.user_agent,
                        dsp_mode=self.dsp_mode,
                    )
                    if hasattr(source, "wait_until_ready"):
                        await source.wait_until_ready()
                if hasattr(source, "has_audio") and not source.has_audio():
                    print(f"[player] Guild {self.guild_id}: invalid/empty audio source for '{track.title}'", flush=True)
                    source.cleanup()
                    self._starting_playback = False
                    if fallback_on_fail:
                        await self.play_next()
                    return False

            if log_play and self.elapsed_offset == 0.0:
                self._schedule_track_log(track)

            if vc.is_playing() or vc.is_paused():
                self._suppress_after = True
                vc.stop()
                await asyncio.sleep(0.08)
            else:
                self._suppress_after = False

            def after_playback(error):
                if getattr(self, "_suppress_after", False):
                    self._suppress_after = False
                    return
                if error:
                    print(f"[player] Playback error in guild {self.guild_id}: {error}", flush=True)
                coro = self._on_track_end()
                asyncio.run_coroutine_threadsafe(coro, self.bot.loop)

            played = False
            for _ in range(8):
                vc = self._get_voice_client()
                if vc and vc.is_connected():
                    try:
                        vc.play(source, after=after_playback)
                        played = True
                        break
                    except discord.ClientException:
                        pass
                await asyncio.sleep(0.35)

            if not played:
                print(f"[player] Guild {self.guild_id}: vc.play() failed/disconnected after retries for '{track.title}'", flush=True)
                source.cleanup()
                self.current = None
                self._cancel_progress_task()
                return False

            self._last_activity = time.time()
            self._idle_since = None
            self._orphaned_since = None
            self.start_time = time.time()
            self._cancel_idle_task()
            self._start_progress_task()

            self._cancel_prefetch_task()
            if self.queue:
                self._prefetch_task = asyncio.create_task(self._prefetch_next_subprocess())

            asyncio.create_task(self._push_vc_status_reliably(track, paused=False))
            asyncio.create_task(self._sync_global_presence())
            return True
        finally:
            self._starting_playback = False

    async def _on_track_end(self, load_failed: bool = False):
        try:
            await self._handle_track_end_inner(load_failed=load_failed)
        except Exception as exc:
            print(f"[player] CRITICAL _on_track_end error: {exc}", flush=True)
            traceback.print_exc()

    async def _handle_track_end_inner(self, load_failed: bool = False):
        if self._restarting:
            self._restarting = False
            if self.current:
                await self._start_playback(self.current, log_play=False)
            self.bot.dispatch("track_end", self)
            return

        played_for = (time.time() - self.start_time) if self.start_time else 0.0
        if (
            not load_failed
            and self.current is not None
            and not getattr(self, "_skipping", False)
            and not self.is_paused
            and played_for < 5.0
            and (not self.current.duration or self.current.duration > 10)
            and getattr(self, "_retry_count", 0) < 2
        ):
            self._retry_count = getattr(self, "_retry_count", 0) + 1
            print(
                f"[player] Stream exited early at {played_for:.2f}s for '{self.current.title}'. "
                f"Auto-recovering (#{self._retry_count})...",
                flush=True,
            )
            if self._retry_count >= 2:
                self.current.stream_url = ""
            await asyncio.sleep(0.4)
            await self._start_playback(self.current, log_play=False)
            self.bot.dispatch("track_end", self)
            return

        self._skipping = False
        self._retry_count = 0
        await self.play_next()
        self.bot.dispatch("track_end", self)

    async def play_now(self, track: Track):
        self._skipping = True
        self.queue.insert(0, track)
        self._last_activity = time.time()
        vc = self._get_voice_client()
        if vc and (vc.is_playing() or self.is_paused):
            vc.stop()
        else:
            await self.play_next()

    def remove_track(self, index: int):
        if 0 <= index < len(self.queue):
            return self.queue.pop(index)
        return None

    def shuffle_queue(self):
        random.shuffle(self.queue)
        if self.queue:
            self._cancel_prefetch_task()
            self._prefetch_task = asyncio.create_task(self._prefetch_next_subprocess())

    def remove_user_tracks(self, user_id: int) -> int:
        before = len(self.queue)
        self.queue = [
            t for t in self.queue
            if t.requester is None or t.requester.id != user_id
        ]
        return before - len(self.queue)

    def remove_duplicates(self) -> int:
        seen = set()
        unique = []
        removed = 0
        for track in self.queue:
            key = track.webpage_url or track.stream_url or f"{track.title}:{track.artist}"
            if key in seen:
                removed += 1
            else:
                seen.add(key)
                unique.append(track)
        self.queue = unique
        return removed

    async def skip(self):
        self._skipping = True
        self.is_paused = False
        self.auto_paused = False
        self._seeked_while_paused = False
        vc = self._get_voice_client()
        if vc and (vc.is_playing() or vc.is_paused()):
            vc.stop()
        else:
            await self.play_next()
        self._last_activity = time.time()

    async def pause(self, auto: bool = False, allowed_users: set[int] | None = None):
        vc = self._get_voice_client()
        if vc and vc.is_playing() and not vc.is_paused():
            vc.pause()
        now = time.time()
        if self.start_time is not None:
            self.elapsed_offset += (now - self.start_time) * self.get_speed_multiplier()
            self.start_time = None
        self.is_paused = True
        self.auto_paused = auto
        self._auto_pause_user_ids = set(allowed_users) if (auto and allowed_users) else set()
        self.pause_timestamp = now
        self.pause_time = now
        if self.current:
            asyncio.create_task(self._push_vc_status_reliably(self.current, paused=True))
            asyncio.create_task(self._sync_global_presence())

    async def resume(self):
        vc = self._get_voice_client()
        if vc is None or self.current is None:
            return

        self.auto_paused = False
        self._auto_pause_user_ids = set()

        if self._seeked_while_paused:
            target_pos = self.elapsed_offset
            self.is_paused = False
            self._seeked_while_paused = False
            self.pause_timestamp = None
            self.pause_time = None
            self._restarting = True
            self.elapsed_offset = max(0.0, float(target_pos))
            self.start_time = time.time()
            if vc.is_playing() or vc.is_paused():
                vc.stop()
            else:
                self._restarting = False
                await self._start_playback(self.current, log_play=False)
            return

        if vc.is_paused():
            vc.resume()
        self.is_paused = False
        self.start_time = time.time()
        self.pause_time = None
        self.pause_timestamp = None
        if self.current:
            asyncio.create_task(self._push_vc_status_reliably(self.current, paused=False))
            asyncio.create_task(self._sync_global_presence())

    async def stop(self, reason: str = "stop"):
        await self.disconnect(reason=reason)

    async def set_volume(self, volume: float):
        self._volume = max(0.0, min(volume, 2.5))
        vc = self._get_voice_client()
        if vc and vc.source:
            vc.source.volume = self._volume
        self._last_activity = time.time()

    async def clear(self) -> int:
        count = len(self.queue)
        self.queue.clear()
        self._cancel_prefetch_task()
        return count

    def get_queue(self) -> list[Track]:
        return list(self.queue)

    def get_now_playing(self) -> Track | None:
        return self.current

    async def _idle_check(self):
        try:
            while True:
                await asyncio.sleep(2)
                if getattr(self, "_disconnecting", False):
                    return
                try:
                    gs = await db.get_guild_settings(self.guild_id)
                    self.always_on_247 = bool(gs.get("always_on_247", self.always_on_247))
                    timeout_s = max(30, int(gs.get("idle_timeout") or self._idle_timeout or IDLE_TIMEOUT_SECONDS))
                except Exception:
                    timeout_s = max(30, int(self._idle_timeout or IDLE_TIMEOUT_SECONDS))

                now = time.time()
                vc = self._get_voice_client()

                if self.is_playing() or self._starting_playback:
                    self._idle_since = None
                elif self.current is None and not self.is_paused and not self.queue:
                    if self._idle_since is None:
                        self._idle_since = now

                if vc is not None and getattr(vc, "channel", None) is not None:
                    self._orphaned_since = None
                    humans = [m for m in vc.channel.members if not m.bot]
                    if len(humans) == 0:
                        if self._empty_since is None:
                            self._empty_since = now
                        if not getattr(self, "always_on_247", False) and (now - self._empty_since >= timeout_s):
                            print(f"[timer] Guild {self.guild_id}: empty VC for {timeout_s}s -> disconnecting.", flush=True)
                            await self.disconnect(reason="idle_check_empty_vc")
                            return
                    else:
                        self._empty_since = None
                else:
                    if self.controller_message is None and self.current is None:
                        return

                if (
                    not getattr(self, "always_on_247", False)
                    and not self.is_playing()
                    and not self.is_paused
                    and not self._starting_playback
                    and self.current is None
                    and not self.queue
                    and self._idle_since is not None
                    and (now - self._idle_since >= timeout_s)
                ):
                    print(f"[timer] Guild {self.guild_id}: idle/Queue Finished for {timeout_s}s -> cleaning up.", flush=True)
                    await self.disconnect(reason="idle_check_qf_timeout")
                    return
        except asyncio.CancelledError:
            pass

    def _cancel_idle_task(self):
        if self._idle_task and not self._idle_task.done():
            self._idle_task.cancel()
        self._idle_task = None

    def get_position(self) -> float:
        if self.is_paused or self.start_time is None:
            return self.elapsed_offset
        return self.elapsed_offset + (time.time() - self.start_time) * self.get_speed_multiplier()

    def seek(self, position_seconds: float):
        if self.current is None:
            return
        target = max(0.0, float(position_seconds))
        if self.current.duration:
            target = min(target, float(self.current.duration))

        self.elapsed_offset = target

        if self.is_paused:
            self._seeked_while_paused = True
            self.start_time = None
            return

        self.start_time = time.time()
        vc = self._get_voice_client()
        if vc is not None and (vc.is_playing() or vc.is_paused()):
            self._restarting = True
            vc.stop()
        else:
            self._restarting = False
            asyncio.create_task(self._start_playback(self.current, log_play=False))


def get_player(bot, guild_id: int) -> MusicPlayer:
    if not hasattr(bot, "_players"):
        bot._players = {}
    if guild_id not in bot._players:
        bot._players[guild_id] = MusicPlayer(bot, guild_id)
    return bot._players[guild_id]
