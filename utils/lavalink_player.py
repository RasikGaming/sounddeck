"""
Lavalink v4.3+ / Wavelink v3.5+ Player Backend (utils/lavalink_player.py)

Implements the same interface as native MusicPlayer with:
  - Native DAVE E2EE voice via Lavalink >= 4.2.0 / 4.3.0 (libdave 0.2.0)
  - 60-second session resuming (survives Python bot restarts mid-song!)
  - Hardware-offloaded DSP filters (equalizer, timescale, rotation, lowPass)
  - Universal resolver + strict official scorer layered above Lavalink
"""

import os
import time
import asyncio
import discord

try:
    import wavelink
except ImportError:
    wavelink = None

from utils.audio_source import Track, get_dsp_info
from utils.player import MusicPlayer


class LavalinkPlayer(MusicPlayer):
    """Wavelink 3.5+ / Lavalink 4.3+ backed player matching MusicPlayer's API."""

    def __init__(self, bot, guild_id: int):
        super().__init__(bot, guild_id)
        self._wl_track = None
        self._sleep_task: asyncio.Task | None = None

    def _get_voice_client(self):
        guild = self.bot.get_guild(self.guild_id)
        if guild and wavelink is not None and isinstance(guild.voice_client, wavelink.Player):
            return guild.voice_client
        return None

    @staticmethod
    def _vc_is_playing(vc) -> bool:
        return bool(vc is not None and getattr(vc, "playing", False))

    @staticmethod
    def _vc_is_paused(vc) -> bool:
        return bool(vc is not None and getattr(vc, "paused", False))

    async def _vc_stop(self, vc):
        if vc is not None:
            await vc.skip(force=True)

    async def play_now(self, track: Track):
        self._skipping = True
        self.queue.insert(0, track)
        self._last_activity = time.time()
        vc = self._get_voice_client()
        if vc and (self._vc_is_playing(vc) or self.is_paused):
            await self._vc_stop(vc)
        else:
            await self.play_next()

    def is_playing(self) -> bool:
        vc = self._get_voice_client()
        return vc is not None and vc.playing and not vc.paused

    async def connect(self, channel: discord.VoiceChannel):
        if wavelink is None:
            raise RuntimeError("wavelink is not installed. Run: pip install wavelink>=3.5.2")
        vc = self._get_voice_client()
        if vc is None:
            vc = await channel.connect(cls=wavelink.Player, self_deaf=True)
            vc.autoplay = wavelink.AutoPlayMode.disabled
        elif vc.channel and vc.channel.id != channel.id:
            await vc.move_to(channel)
        await self.apply_guild_settings()
        await vc.set_volume(int(round(self._volume * 100)))
        await self.sync_sponsorblock(vc, self.sponsorblock_enabled)
        self._empty_since = None
        self._idle_since = None
        self._orphaned_since = None
        self._last_activity = time.time()

    async def move_to(self, new_channel: discord.VoiceChannel) -> str:
        vc = self._get_voice_client()
        old_channel = vc.channel if (vc and getattr(vc, "channel", None)) else None
        if self.empty_channel_timer and not self.empty_channel_timer.done():
            self.empty_channel_timer.cancel()
            self.empty_channel_timer = None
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
            action = "moved"
        self._empty_since = None
        self._orphaned_since = None
        self._last_activity = time.time()
        if self.current:
            if self.is_paused and getattr(self, "auto_paused", False):
                await self.resume()
            asyncio.create_task(self._push_vc_status_reliably(self.current, paused=self.is_paused))
            asyncio.create_task(self._sync_global_presence())
        return action

    async def sync_sponsorblock(self, vc=None, enabled: bool = True):
        """Enable/disable SponsorBlock categories via Lavalink v4 plugin REST API."""
        vc = vc or self._get_voice_client()
        node = getattr(vc, "node", None) if vc else None
        sess = getattr(self.bot, "session", None)
        sid = getattr(node, "session_id", None) if node else None
        uri = str(getattr(node, "uri", "")).rstrip("/") if node else ""
        pw = getattr(node, "password", "") if node else ""
        if not (sess and not sess.closed and sid and uri):
            return
        url = f"{uri}/v4/sessions/{sid}/players/{self.guild_id}/sponsorblock/categories"
        hdrs = {"Authorization": pw, "Content-Type": "application/json"}
        try:
            if enabled:
                async with sess.put(url, headers=hdrs, json=["sponsor", "intro", "outro", "music_offtopic"]) as r:
                    await r.read()
            else:
                async with sess.delete(url, headers=hdrs) as r:
                    await r.read()
        except Exception:
            pass

    async def _apply_lavalink_filters(self, vc, mode: str):
        if vc is None or wavelink is None:
            return
        filters = wavelink.Filters()
        if mode == "bass":
            filters.equalizer.set(bands=[{"band": 0, "gain": 0.25}, {"band": 1, "gain": 0.22}, {"band": 2, "gain": 0.14}])
        elif mode == "vocal":
            filters.equalizer.set(bands=[{"band": 0, "gain": -0.1}, {"band": 8, "gain": 0.14}, {"band": 9, "gain": 0.18}, {"band": 10, "gain": 0.12}])
        elif mode == "slowed":
            filters.timescale.set(speed=0.86, pitch=0.88, rate=1.0)
        elif mode == "nightcore":
            filters.timescale.set(speed=1.20, pitch=1.18, rate=1.0)
        elif mode == "8d":
            filters.rotation.set(rotation_hz=0.125)
        elif mode == "studio":
            filters.equalizer.set(bands=[{"band": 0, "gain": 0.06}, {"band": 1, "gain": 0.04}, {"band": 13, "gain": 0.05}])
        await vc.set_filters(filters)

    async def set_dsp(self, mode: str) -> tuple[str, str]:
        name, spec, _, _ = get_dsp_info(mode)
        self.dsp_mode = mode
        vc = self._get_voice_client()
        if vc is not None:
            await self._apply_lavalink_filters(vc, mode)
        return name, spec

    async def _resolve_playable(self, track: Track):
        """Find exact playable in Lavalink using our strict official scorer first."""
        if wavelink is None:
            return None
        from uni_music_links import is_native_audio_url as is_native_ytdlp_url
        query = track.webpage_url if (track.webpage_url and is_native_ytdlp_url(track.webpage_url)) else None
        if not query:
            lead = self.source_manager._clean_artist_label(track.artist)
            clean_t = self.source_manager._clean_song_title(track.title)
            search_str = f"{lead} - {clean_t}" if lead and lead != "Unknown Artist" else clean_t
            flat = await self.source_manager._extract_info(f"ytsearch6:{search_str}", flat=True, download=False)
            entries = [e for e in (flat.get("entries") or []) if e] if flat else []
            if entries:
                ranked = sorted(
                    enumerate(entries),
                    key=lambda p: self.source_manager._score_metadata_candidate(
                        p[1], p[0], clean_t, track.artist, (track.duration or 0) * 1000
                    ),
                    reverse=True,
                )
                vid = ranked[0][1].get("id", "")
                if vid:
                    query = f"https://www.youtube.com/watch?v={vid}"
            if not query:
                query = f"ytsearch:{search_str}"

        try:
            results = await wavelink.Playable.search(query)
        except Exception:
            results = None
            if not query.startswith("ytsearch:"):
                lead = self.source_manager._clean_artist_label(track.artist)
                clean_t = self.source_manager._clean_song_title(track.title)
                try:
                    results = await wavelink.Playable.search(f"ytsearch:{lead} {clean_t}".strip())
                except Exception:
                    results = None
        if not results:
            return None
        if isinstance(results, wavelink.Playlist):
            return results.tracks[0] if results.tracks else None
        return results[0]

    async def _start_playback(self, track: Track, log_play: bool = False, fallback_on_fail: bool = True) -> bool:
        self._starting_playback = True
        try:
            vc = self._get_voice_client()
            if vc is None:
                self.current = None
                return False
            playable = await self._resolve_playable(track)
            if playable is None:
                return False
            self._wl_track = playable
            if playable.uri and not track.webpage_url:
                track.webpage_url = playable.uri
            if playable.artwork and not track.thumbnail:
                track.thumbnail = playable.artwork
            if playable.length and not track.duration:
                track.duration = playable.length / 1000.0
            await self._apply_lavalink_filters(vc, self.dsp_mode)
            start_ms = int(max(0.0, self.elapsed_offset) * 1000)
            self._suppress_after = False
            await vc.play(playable, start=start_ms, volume=int(round(self._volume * 100)))
            if log_play and self.elapsed_offset == 0.0:
                self._schedule_track_log(track)
            self._last_activity = time.time()
            self._idle_since = None
            self._orphaned_since = None
            self.start_time = time.time()
            self._cancel_idle_task()
            self._start_progress_task()
            asyncio.create_task(self._push_vc_status_reliably(track, paused=False))
            asyncio.create_task(self._sync_global_presence())
            return True
        except Exception as exc:
            print(f"[lavalink] Playback error: {exc}", flush=True)
            return False
        finally:
            self._starting_playback = False

    async def pause(self, auto: bool = False, allowed_users: set[int] | None = None):
        vc = self._get_voice_client()
        if vc and getattr(vc, "position", None) is not None and vc.position > 0:
            self.elapsed_offset = float(vc.position) / 1000.0
            self.start_time = None
        if vc and vc.playing and not vc.paused:
            await vc.pause(True)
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
        await vc.pause(False)
        self.is_paused = False
        self.start_time = time.time()
        self.pause_time = None
        self.pause_timestamp = None
        asyncio.create_task(self._push_vc_status_reliably(self.current, paused=False))
        asyncio.create_task(self._sync_global_presence())

    async def skip(self):
        self._skipping = True
        self.is_paused = False
        self.auto_paused = False
        vc = self._get_voice_client()
        if vc and (vc.playing or vc.paused):
            await vc.skip(force=True)
        else:
            await self.play_next()
        self._last_activity = time.time()

    async def set_volume(self, volume: float):
        self._volume = max(0.0, min(volume, 2.5))
        vc = self._get_voice_client()
        if vc:
            await vc.set_volume(int(round(self._volume * 100)))
        self._last_activity = time.time()

    def seek(self, position_seconds: float):
        if self.current is None:
            return
        target = max(0.0, float(position_seconds))
        if self.current.duration:
            target = min(target, float(self.current.duration))
        self.elapsed_offset = target
        self.start_time = None if self.is_paused else time.time()
        vc = self._get_voice_client()
        if vc is not None:
            asyncio.create_task(vc.seek(int(target * 1000)))

    def get_position(self) -> float:
        vc = self._get_voice_client()
        if vc and vc.playing and not self.is_paused:
            return max(0.0, (vc.position or 0) / 1000.0)
        return super().get_position()

    async def disconnect(self, reason: str = "unspecified"):
        cur_task = asyncio.current_task()
        if self._sleep_task and self._sleep_task is not cur_task and not self._sleep_task.done():
            self._sleep_task.cancel()
        self._sleep_task = None
        self._suppress_after = True
        await super().disconnect(reason=reason)


def get_backend_player(bot, guild_id: int):
    """Unified factory returning LavalinkPlayer or native MusicPlayer."""
    if not hasattr(bot, "_players"):
        bot._players = {}
    if guild_id not in bot._players:
        backend = os.environ.get("AUDIO_BACKEND", "native").strip().lower()
        if backend == "lavalink" and wavelink is not None:
            bot._players[guild_id] = LavalinkPlayer(bot, guild_id)
        else:
            bot._players[guild_id] = MusicPlayer(bot, guild_id)
    return bot._players[guild_id]
