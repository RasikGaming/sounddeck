"""
Music Cog v4.0 — 100% Components V2 Studio OS (Zero Legacy Embeds, 28 Custom Icons)
"""

import json
import time
import asyncio
import urllib.parse

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

from utils.config import get_guild_color, get_guild_themed_icon
from utils.database import db
from utils.permissions import check_control_access, check_cooldown, is_safe_public_url, parse_import_payload
from utils.player import IDLE_TIMEOUT_SECONDS, MusicPlayer
from utils.lavalink_player import get_backend_player as get_player
from utils.audio_source import Track, DSP_PRESETS, get_dsp_info, invalidate_cached_track, is_suspicious_artist_or_title
from utils.player_ui import (
    StudioCardLayout,
    StudioPlayerLayout,
    QueueFinishedLayout,
    TrackAddedLayout,
    StudioQueueLayout,
    StudioLogsLayout,
    LikedSongLayout,
    b_ico,
    build_banner_file,
)


class MusicCog(commands.Cog):
    """v4.0 SoundDeck Studio Music Cog — 100% Components V2 & Async DB."""

    def __init__(self, bot):
        self.bot = bot
        self._watchdog_task: asyncio.Task | None = None
        self._orphan_vc_since: dict[int, float] = {}

    async def cog_load(self):
        self._watchdog_task = asyncio.create_task(self._voice_watchdog_loop())

    async def cog_unload(self):
        if self._watchdog_task and not self._watchdog_task.done():
            self._watchdog_task.cancel()
        self._watchdog_task = None

    @property
    def brand(self):
        return self.bot.brand

    async def _guild_color(self, ctx: commands.Context) -> discord.Color:
        return await get_guild_color(self.brand, ctx.guild.id if ctx.guild else None)

    def _card(
        self,
        title: str,
        body: str,
        *,
        error: bool = False,
        color: discord.Color | None = None,
        thumbnail: str = "",
        banner: str = "",
        link_buttons: list[tuple[str, str]] | None = None,
    ) -> StudioCardLayout:
        b = self.brand
        return StudioCardLayout(
            b,
            title,
            body,
            color=(b.error_color if error else (color or b.color)),
            thumbnail=thumbnail,
            banner=banner,
            link_buttons=link_buttons,
        )

    def _error_card(self, message: str) -> StudioCardLayout:
        return self._card(f"{self.brand.symbol} STUDIO ALERT", message, error=True)

    async def _check_request_channel(self, ctx: commands.Context) -> bool:
        if not ctx.guild or ctx.author.guild_permissions.manage_guild:
            return True
        gs = await db.get_guild_settings(ctx.guild.id)
        req_ch = int(gs.get("request_channel_id") or 0)
        if req_ch and ctx.channel.id != req_ch:
            await self._send_v2(ctx, self._error_card(f"Use <#{req_ch}> for music commands in this server."))
            return False
        return True

    async def _require_control(self, ctx: commands.Context, player: MusicPlayer) -> bool:
        ok, reason = await check_control_access(ctx.guild.id, ctx.author, player)
        if not ok:
            await self._send_v2(ctx, self._error_card(reason))
            return False
        return True

    async def _send_v2(
        self, ctx: commands.Context, layout: discord.ui.LayoutView, persistent_prefix: bool = False
    ):
        if ctx.guild:
            g_col = await get_guild_color(self.brand, ctx.guild.id)
            for item in getattr(layout, "children", []):
                if hasattr(item, "accent_colour") and item.accent_colour != self.brand.error_color:
                    item.accent_colour = g_col
        try:
            if ctx.interaction is not None:
                await ctx.send(view=layout, ephemeral=True)
            else:
                await ctx.send(view=layout, delete_after=60 if persistent_prefix else 5)
        except discord.HTTPException:
            pass

    @staticmethod
    def _parse_timestamp(ts: str) -> float | None:
        ts = ts.strip()
        parts = ts.split(":")
        try:
            if len(parts) == 1:
                return float(parts[0])
            if len(parts) == 2:
                return int(parts[0]) * 60 + float(parts[1])
            if len(parts) == 3:
                return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
        except ValueError:
            return None
        return None

    @staticmethod
    def _format_time(seconds: float) -> str:
        return MusicPlayer.format_time(seconds)

    async def _build_control_layout(
        self, player: MusicPlayer, ctx: commands.Context
    ) -> StudioPlayerLayout:
        like_count = 0
        if player.current and player.current.webpage_url:
            try:
                like_count = await db.get_url_like_count(player.current.webpage_url)
            except Exception:
                like_count = 0
        return StudioPlayerLayout(self, player, ctx, like_count=like_count)

    async def _refresh_controller_tick(self, player: MusicPlayer):
        """Called every 2.5s by _progress_loop to animate the Components V2 player."""
        if not player.controller_message or not player.current or not player._controller_ctx:
            return
        layout = await self._build_control_layout(player, player._controller_ctx)
        try:
            await player.controller_message.edit(view=layout)
        except discord.NotFound:
            player.controller_message = None
        except discord.HTTPException:
            pass

    async def _update_controller(self, ctx: commands.Context, player: MusicPlayer):
        if player.current is None or ctx is None:
            return
        lock = getattr(player, "_controller_lock", None)
        if lock is None:
            player._controller_lock = asyncio.Lock()
            lock = player._controller_lock

        async with lock:
            if player.current is None:
                return
            layout = await self._build_control_layout(player, ctx)
            player._controller_ctx = ctx
            if player.controller_message:
                try:
                    bf = build_banner_file(self.brand, player, isinstance(layout, QueueFinishedLayout) or player.is_paused) if (isinstance(layout, QueueFinishedLayout) or getattr(player, '_swap_banner_next', False)) else None
                    player._swap_banner_next = False
                    await player.controller_message.edit(view=layout, attachments=[bf]) if bf else await player.controller_message.edit(view=layout)
                    return
                except discord.HTTPException:
                    player.controller_message = None

            try:
                bf = build_banner_file(self.brand, player, player.is_paused)
                msg = await ctx.channel.send(view=layout, file=bf) if bf else await ctx.channel.send(view=layout)
                player.controller_message = msg
                player.controller_channel = msg.channel.id
            except discord.HTTPException:
                pass

    # ── Hybrid Commands (100% Components V2) ──────────────────────────

    @commands.hybrid_command(name="play", aliases=["p"])
    @app_commands.describe(query="Song name or link (Spotify, Apple Music, YouTube, JioSaavn, Deezer & more)")
    async def play(self, ctx: commands.Context, *, query: str):
        """Play a song or playlist from Spotify, YouTube, Apple Music & more."""
        b = self.brand
        if not ctx.author.voice:
            await ctx.defer(ephemeral=True)
            await self._send_v2(ctx, self._error_card("Join a voice channel first!"))
            return
        ok_u, u_err = is_safe_public_url(query)
        if not ok_u:
            await ctx.defer(ephemeral=True)
            return await self._send_v2(ctx, self._error_card(u_err))
        ok_cd, rem = check_cooldown("play", ctx.author.id, 2.0)
        if not ok_cd:
            await ctx.defer(ephemeral=True)
            return await self._send_v2(ctx, self._error_card(f"Please wait `{rem}s` before queueing again."))

        gs = await db.get_guild_settings(ctx.guild.id)
        req_ch = int(gs.get('request_channel_id') or 0)
        if req_ch and ctx.channel.id != req_ch and not ctx.author.guild_permissions.manage_guild:
            await ctx.defer(ephemeral=True)
            return await self._send_v2(ctx, self._error_card(f'Use <#{req_ch}> for music commands in this server.'))
        player = get_player(self.bot, ctx.guild.id)
        await player.apply_guild_settings()
        g_col = getattr(player, "guild_accent_color", None) or await self._guild_color(ctx)
        connect_task = asyncio.create_task(player.connect(ctx.author.voice.channel))
        resolve_task = asyncio.create_task(player.source_manager.resolve(query, ctx.author))


        load_ico = getattr(player, "guild_emojis", {}).get("loading") or get_guild_themed_icon(self.bot, ctx.guild.id if ctx.guild else None, "loading") or "🔍"
        search_card = self._card(
            f"{load_ico}  {b.symbol} STUDIO ENGINE • RESOLVING STREAM",
            f"Resolving 48kHz studio audio for `{query[:80]}`...",
            color=g_col,
        )
        searching_msg = None
        try:
            if ctx.interaction is not None:
                searching_msg = await ctx.send(view=search_card, ephemeral=True)
            else:
                searching_msg = await ctx.send(view=search_card, delete_after=15)
        except discord.HTTPException:
            pass

        try:
            await connect_task
        except (discord.Forbidden, discord.HTTPException, TimeoutError, asyncio.TimeoutError, discord.ClientException) as exc:
            resolve_task.cancel()
            resolve_task.add_done_callback(lambda t: None if t.cancelled() else t.exception())
            print(f"[voice] /play connect failed in guild {ctx.guild.id}: {type(exc).__name__}: {exc}", flush=True)
            is_to = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
            err = self._error_card(
                "Voice connection timed out — please retry in a few seconds."
                if is_to else "Cannot join your voice channel."
            )
            if searching_msg:
                try:
                    await searching_msg.edit(view=err)
                    return
                except discord.HTTPException:
                    pass
            await self._send_v2(ctx, err)
            return

        tracks = await resolve_task
        if not tracks:
            err = self._error_card("No matching audio streams found.")
            if searching_msg:
                try:
                    await searching_msg.edit(view=err)
                    return
                except discord.HTTPException:
                    pass
            await self._send_v2(ctx, err)
            return

        player._controller_ctx = ctx

        if len(tracks) > 1:
            was_active = player.is_actively_running()
            player.enqueue_many(tracks)
            if not was_active:
                player._swap_banner_next = True
                player.current = None
                await player.play_next()
                desc = f"Loaded **{len(tracks)}** tracks into the studio queue and started playback."
            else:
                desc = f"Appended **{len(tracks)}** tracks to the upcoming studio queue."
            pl_card = self._card(
                f"{b_ico(b, 'queue', '📋')}  {b.symbol} STUDIO PLAYLIST LOADED",
                desc,
                color=g_col,
            )
            await self._update_controller(ctx, player)
            if searching_msg:
                try:
                    if ctx.interaction is not None:
                        await searching_msg.edit(view=pl_card)
                    else:
                        await searching_msg.delete()
                except discord.HTTPException:
                    pass
        else:
            was_playing = player.is_actively_running()
            pos = 1 if not was_playing else len(player.queue) + 1
            await player.add_track(tracks[0])

            if not was_playing:
                player._swap_banner_next = True
                player.start_time = time.time()
            await self._update_controller(ctx, player)

            if was_playing:
                added_layout = TrackAddedLayout(self, player, tracks[0], pos, ctx.author, color=g_col)
                if searching_msg:
                    try:
                        await searching_msg.edit(view=added_layout)
                    except discord.HTTPException:
                        pass
            else:
                start_card = self._card(
                    f"{b_ico(b, 'play', '▶️')}  {b.symbol} STUDIO STREAM INITIALIZED",
                    f"**[{tracks[0].title}]({tracks[0].webpage_url})**\nby **{tracks[0].artist}** • `{tracks[0].format_duration()}`",
                    thumbnail=tracks[0].thumbnail or "",
                    color=g_col,
                )
                if searching_msg:
                    try:
                        if ctx.interaction is not None:
                            await searching_msg.edit(view=start_card)
                        else:
                            await searching_msg.delete()
                    except discord.HTTPException:
                        pass

    @play.autocomplete("query")
    async def _query_autocomplete(self, interaction: discord.Interaction, current: str):
        current = current.strip()
        if not current:
            return []
        try:
            url = (
                "https://suggestqueries.google.com/complete/search"
                f"?client=firefox&ds=yt&q={urllib.parse.quote_plus(current)}"
            )
            session = getattr(self.bot, "session", None)
            if session is None or session.closed:
                return []
            async with session.get(url, timeout=aiohttp.ClientTimeout(total=2.0)) as resp:
                raw_text = await resp.text()
            data = json.loads(raw_text)
            choices = []
            if isinstance(data, list) and len(data) > 1:
                for item in data[1][:10]:
                    if isinstance(item, str) and item.strip():
                        s = item.strip()[:95]
                        choices.append(app_commands.Choice(name=s, value=s))
            return choices
        except Exception:
            return []

    @commands.hybrid_command(name="dsp", aliases=["filter", "eq"])
    @app_commands.describe(preset="Choose an audio filter preset")
    @app_commands.choices(
        preset=[
            app_commands.Choice(name="Studio Master (48kHz Compand)", value="studio"),
            app_commands.Choice(name="Sub-Bass Boost (+5dB 65Hz Shelf)", value="bass"),
            app_commands.Choice(name="Vocal Clarity (Presence + HPF)", value="vocal"),
            app_commands.Choice(name="Slowed + Reverb (0.86x + Hall)", value="slowed"),
            app_commands.Choice(name="Nightcore (1.20x Speed/Pitch)", value="nightcore"),
            app_commands.Choice(name="8D Spatial (Binaural Orbit)", value="8d"),
            app_commands.Choice(name="Pure Flat (Bit-Perfect 48kHz)", value="flat"),
        ]
    )
    async def dsp_cmd(self, ctx: commands.Context, preset: str = None):
        """Apply live audio filters (Bass Boost, Slowed, Nightcore, 8D & more)."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        dsp_ico = b_ico(b, "dsp", "🎛️")
        player = get_player(self.bot, ctx.guild.id)

        if preset is None:
            name, spec, _, _ = get_dsp_info(player.dsp_mode)
            await self._send_v2(
                ctx,
                self._card(
                    f"{dsp_ico}  {b.symbol} STUDIO MASTERING DSP RACK",
                    f"**Active Preset:** `{name}` (`{spec}`)\n\n"
                    "-# Presets: `studio`, `bass`, `vocal`, `slowed`, `nightcore`, `8d`, `flat`\n"
                    "-# Switch DSP live anytime from the Row 3 dropdown inside the player.",
                ),
            )
            return

        if not await self._require_control(ctx, player):
            return
        key = preset.strip().lower()
        if key not in DSP_PRESETS:
            await self._send_v2(
                ctx,
                self._error_card(
                    "Invalid DSP preset. Choose: `studio`, `bass`, `vocal`, `slowed`, `nightcore`, `8d`, or `flat`."
                ),
            )
            return

        name, spec = await player.set_dsp(key)
        await self._send_v2(
            ctx,
            self._card(
                f"{dsp_ico}  {b.symbol} STUDIO DSP • ENGAGED",
                f"**Active Mastering Filter:** **`{name}`**\n"
                f"-# Specification: `{spec}` • Applied live at `{self._format_time(player.get_position())}`",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="logs", aliases=["history", "userlogs"])
    @app_commands.describe(user="Optional: Filter play logs for a specific server member")
    async def logs(self, ctx: commands.Context, user: discord.Member = None):
        """View listening stats, user play counts & top tracks."""
        await ctx.defer(ephemeral=True)
        g_col = await get_guild_color(self.brand, ctx.guild.id if ctx.guild else None)
        layout = StudioLogsLayout(self.brand, ctx.guild, target_user=user, color=g_col)
        await layout.rebuild_async()
        await self._send_v2(ctx, layout, persistent_prefix=True)

    @commands.hybrid_command(name="skip", aliases=["s"])
    async def skip(self, ctx: commands.Context):
        """Skip the currently playing track."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if not player.is_playing() and (player.current is None or not player.is_paused):
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        skipped = player.current
        next_str = (
            f"**{player.queue[0].title}** — `{player.queue[0].artist}`"
            if player.queue
            else ("`Smart Autoplay Track`" if player.autoplay else "`End of Queue`")
        )
        vc = player._get_voice_client()
        was_vc_active = bool(vc and (player._vc_is_playing(vc) or player._vc_is_paused(vc)))
        await player.skip()
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'skip', '⏭️')}  {b.symbol} STUDIO TRANSPORT • SKIPPED",
                f"Skipped **{skipped.title if skipped else 'Track'}**\n-# ❯ Up Next: {next_str}",
            ),
        )
        if not was_vc_active:
            await self._update_controller(ctx, player)

    @commands.hybrid_command(name="queue", aliases=["q"])
    async def queue(self, ctx: commands.Context):
        """Browse, shuffle, jump to, or edit the upcoming queue."""
        await ctx.defer(ephemeral=True)
        player = get_player(self.bot, ctx.guild.id)
        if not player.queue and not player.current:
            await self._send_v2(ctx, self._error_card("The studio queue is currently empty."))
            return
        await self._send_v2(ctx, StudioQueueLayout(self, player), persistent_prefix=True)

    @commands.hybrid_command(name="stop")
    async def stop(self, ctx: commands.Context):
        """Stop playback, clear the queue, and disconnect."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'stop', '⏹️')}  {b.symbol} STUDIO TRANSPORT • SESSION ENDED",
                "Stopped playback, cleared the queue, and disconnected from voice.",
            ),
        )
        await player.stop(reason="cmd_stop")

    @commands.hybrid_command(name="pause")
    async def pause(self, ctx: commands.Context):
        """Pause the current track."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if player.is_paused:
            await self._send_v2(ctx, self._error_card("Playback is already paused."))
            return
        if not player.is_playing():
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        await player.pause()
        player._swap_banner_next = True
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'pause', '⏸️')}  {b.symbol} STUDIO TRANSPORT • PAUSED",
                f"**[{player.current.title}]({player.current.webpage_url})**\n\n"
                f"{player.get_progress_bar()}\n"
                "-# Use `/resume` or click Play on the deck to continue.",
                thumbnail=player.current.thumbnail or "",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="resume")
    async def resume(self, ctx: commands.Context):
        """Resume paused playback."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if not player.is_paused:
            await self._send_v2(ctx, self._error_card("Playback is not paused."))
            return
        await player.resume()
        player._swap_banner_next = True
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'play', '▶️')}  {b.symbol} STUDIO TRANSPORT • RESUMED",
                f"**[{player.current.title}]({player.current.webpage_url})**\n\n"
                f"{player.get_progress_bar()}",
                thumbnail=player.current.thumbnail or "",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="np", aliases=["now"])
    async def np(self, ctx: commands.Context):
        """See what song is currently playing."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not player.current:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        t = player.current
        eq = getattr(player, "guild_emojis", {}).get("eq_live") or get_guild_themed_icon(self.bot, ctx.guild.id if ctx.guild else None, "eq_live") or "◉"
        dsp_name, dsp_spec, _, _ = get_dsp_info(player.dsp_mode)
        banner = (
            getattr(b, "paused_banner_url", "")
            if player.is_paused
            else getattr(b, "banner_url", "")
        )
        await self._send_v2(
            ctx,
            self._card(
                f"{eq}  {b.symbol} NOW PLAYING • `{player.get_animated_eq()}`",
                f"**[{t.title}]({t.webpage_url})**\nby **{t.artist}**\n\n"
                f"{player.get_progress_bar()}\n"
                f"-# {b_ico(b, 'dsp', '🎛️')} `{dsp_name}` • `48kHz Opus`",
                thumbnail=t.thumbnail or "",
                banner=banner,
            ),
        )

    @commands.hybrid_command(name="player", aliases=["panel", "deck", "controller"])
    async def player_cmd(self, ctx: commands.Context):
        """Move or refresh the music player in this channel."""
        await ctx.defer(ephemeral=True)
        b = self.brand

        player = get_player(self.bot, ctx.guild.id)
        if not player.current:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return

        if player.controller_message:
            try:
                await player.controller_message.delete()
            except discord.HTTPException:
                pass
            player.controller_message = None

        if not player.is_actively_running():
            await player._start_playback(player.current, log_play=False)

        player._controller_ctx = ctx
        player.controller_channel = ctx.channel.id
        await self._update_controller(ctx, player)
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'dsp', '🎛️')}  {b.symbol} STUDIO DECK • RELOCATED",
                f"Spawned a fresh **Now Playing** deck in {ctx.channel.mention}.",
            ),
        )

    @commands.hybrid_command(name="join", aliases=["move", "summon", "j"])
    async def join_cmd(self, ctx: commands.Context):
        """Summon the bot or move music to your current voice channel."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        if not ctx.author.voice or not ctx.author.voice.channel:
            await self._send_v2(ctx, self._error_card("Join a voice channel first!"))
            return

        target_chan = ctx.author.voice.channel
        player = get_player(self.bot, ctx.guild.id)
        try:
            action = await player.move_to(target_chan)
        except (discord.Forbidden, discord.HTTPException, TimeoutError, asyncio.TimeoutError, discord.ClientException) as exc:
            print(f"[voice] /join failed in guild {ctx.guild.id}: {type(exc).__name__}: {exc}", flush=True)
            is_to = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
            await self._send_v2(
                ctx, self._error_card(
                    "Voice connection timed out — please retry in a few seconds."
                    if is_to else f"I don't have permission to join {target_chan.mention}."
                )
            )
            return

        vol_ico = b_ico(b, "vol", "🔊")
        if action == "already_here":
            msg = f"Already connected in {target_chan.mention}."
        elif action == "moved":
            track_note = (
                f"\n-# Continuing **{player.current.title}** at `{self._format_time(player.get_position())}`."
                if player.current
                else ""
            )
            msg = f"Moved studio deck seamlessly to {target_chan.mention}.{track_note}"
        else:
            msg = f"Connected to {target_chan.mention} and ready for 48kHz playback."

        await self._send_v2(
            ctx,
            self._card(f"{vol_ico}  {b.symbol} VOICE CHANNEL SYNCED", msg),
        )
        if player.current:
            player._controller_ctx = ctx
            await self._update_controller(ctx, player)

    @commands.hybrid_command(name="refetch", aliases=["fixtrack", "recheck"])
    async def refetch_cmd(self, ctx: commands.Context):
        """Force-purge the current cached song and re-fetch the official studio version."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not player.current:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return

        if not await self._require_control(ctx, player):
            return
        ok_cd, rem = check_cooldown("refetch", ctx.author.id, 5.0)
        if not ok_cd:
            return await self._send_v2(ctx, self._error_card(f"Wait `{rem}s` before refetching again."))
        old = player.current
        pos = player.get_position()
        invalidate_cached_track(old.webpage_url, old.title, old.artist)
        best = await player.source_manager.find_best_match(
            old.artist, old.title, (old.duration or 0) * 1000, bypass_cache=True
        )
        if not best or not best.get("stream_url"):
            await self._send_v2(ctx, self._error_card("Could not find a better official match."))
            return

        old.stream_url = best["stream_url"]
        old.webpage_url = best["webpage_url"]
        old.title = best["title"]
        old.artist = best["artist"]
        old.thumbnail = best.get("thumbnail") or old.thumbnail
        old.duration = best.get("duration") or old.duration
        old.user_agent = best.get("user_agent") or old.user_agent
        player.elapsed_offset = min(pos, float(old.duration)) if old.duration else pos
        await player._start_playback(old, log_play=False)
        await self._update_controller(ctx, player)
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'dsp', '🎛️')}  {b.symbol} TRACK RE-FETCHED",
                f"Purged old cache and locked onto:\n**[{old.title}]({old.webpage_url})** — `{old.artist}`",
                thumbnail=old.thumbnail or "",
            ),
        )

    @commands.hybrid_command(name="clear")
    async def clear(self, ctx: commands.Context):
        """Clear all upcoming tracks in the queue."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        count = await player.clear()
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'trash', '🗑️')}  {b.symbol} STUDIO QUEUE • PURGED",
                f"Cleared **`{count}`** upcoming track(s) from the queue.",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="volume", aliases=["vol"])
    @app_commands.describe(vol="Volume percentage (0 - 250)")
    async def volume(self, ctx: commands.Context, vol: float = None):
        """Adjust playback volume (0% to 250%)."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if vol is not None:
            if not await self._require_control(ctx, player):
                return
            scaled = max(0.0, min(vol / 100.0, 2.5))
            await player.set_volume(scaled)

        pct = int(round(player.volume * 100))
        filled = min(10, int(round((pct / 250.0) * 10)))
        meter = "█" * filled + "░" * (10 - filled)
        vol_ico = b_ico(b, "mute", "🔇") if pct == 0 else b_ico(b, "vol", "🔊")
        gain_mode = (
            "Muted (0%)"
            if pct == 0
            else (
                "Unity Reference (100%)"
                if pct == 100
                else ("Studio Boost (>100%)" if pct > 100 else "Attenuated (<100%)")
            )
        )
        await self._send_v2(
            ctx,
            self._card(
                f"{vol_ico}  {b.symbol} STUDIO GAIN • OUTPUT LEVEL",
                f"**Output Level:** `{pct}%`\n\n`0%` `{meter}` `250%`\n\n"
                f"-# Mode: **{gain_mode}** • DSP: **{player.get_dsp_label()}**",
            ),
        )
        if vol is not None:
            await self._update_controller(ctx, player)

    @commands.hybrid_command(name="autoplay", aliases=["ap"])
    async def autoplay(self, ctx: commands.Context):
        """Toggle smart same-genre autoplay when the queue ends."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        player.autoplay = not player.autoplay
        state = "ON" if player.autoplay else "OFF"
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'autoplay', '🔄')}  {b.symbol} STUDIO ENGINE • AUTOPLAY {state}",
                f"Smart Autoplay is now **`{state}`**.\n"
                f"-# {'Official artist tracks will auto-queue when the queue ends.' if player.autoplay else 'Playback will stop when the queue finishes.'}",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="shuffle", aliases=["sh"])
    async def shuffle(self, ctx: commands.Context):
        """Shuffle the upcoming queue."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if not player.queue:
            await self._send_v2(ctx, self._error_card("The upcoming queue is empty."))
            return
        player.shuffle_queue()
        nxt = player.queue[0]
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'shuffle', '🔀')}  {b.symbol} STUDIO QUEUE • SHUFFLED",
                f"Randomized **`{len(player.queue)}`** upcoming track(s).\n-# ❯ Up Next: **{nxt.title}** — `{nxt.artist}`",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="removedupes", aliases=["dupes"])
    async def removedupes(self, ctx: commands.Context):
        """Remove duplicate tracks from the upcoming queue."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        count = player.remove_duplicates()
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'trash', '🗑️')}  {b.symbol} STUDIO QUEUE • DEDUPLICATED",
                f"Removed **`{count}`** duplicate track(s).\n-# Remaining Queue: `{len(player.queue)} track(s)`",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="leavecleanup")
    async def leavecleanup(self, ctx: commands.Context):
        """Remove queued songs from members who left the voice channel."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        vc = player._get_voice_client()
        if not vc or not vc.channel:
            await self._send_v2(ctx, self._error_card("Bot is not connected to voice."))
            return
        present = {m.id for m in vc.channel.members if not m.bot}
        before = len(player.queue)
        player.queue = [
            t for t in player.queue
            if t.requester is None or t.requester.id in present
        ]
        removed = before - len(player.queue)
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'trash', '🗑️')}  {b.symbol} STUDIO QUEUE • ABSENT CLEANUP",
                f"Purged **`{removed}`** track(s) queued by members no longer in voice.",
            ),
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="like")
    async def like(self, ctx: commands.Context):
        """Toggle the currently playing song in your Liked Songs."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        track = player.current
        if not track:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return

        now_liked, total_likes = await db.toggle_like(
            ctx.author.id,
            track.title,
            track.artist,
            track.webpage_url,
            track.duration or 0,
            track.thumbnail or "",
            getattr(track, "provider", "YouTube"),
        )
        if not now_liked:
            card = self._card(
                f"{b_ico(b, 'like_off', '🤍')}  {b.symbol} STUDIO VAULT • REMOVED",
                f"Removed **[{track.title}]({track.webpage_url})** from your collection.\n-# Vault Collection: `{total_likes} track(s)`",
            )
        else:
            card = self._card(
                f"{b_ico(b, 'like_on', '❤️')}  {b.symbol} STUDIO VAULT • SAVED",
                f"Saved **[{track.title}]({track.webpage_url})** — `{track.artist}`\n-# Vault Collection: `{total_likes} track(s)` • Use `/viewliked` to browse",
                thumbnail=track.thumbnail or "",
            )
        await self._send_v2(ctx, card)
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="playliked", aliases=["pl"])
    async def playliked(self, ctx: commands.Context):
        """Play a random song from your Liked Songs."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        if not await self._check_request_channel(ctx):
            return
        row = await db.get_random_liked(ctx.author.id)
        if not row:
            await self._send_v2(ctx, self._error_card("You have no liked songs saved yet."))
            return
        url, saved_title, saved_artist, saved_dur, saved_thumb, _saved_prov = row
        if not ctx.author.voice:
            await self._send_v2(ctx, self._error_card("Join a voice channel first!"))
            return

        player = get_player(self.bot, ctx.guild.id)
        try:
            await player.connect(ctx.author.voice.channel)
        except (discord.Forbidden, discord.HTTPException, TimeoutError, asyncio.TimeoutError, discord.ClientException) as exc:
            print(f"[voice] /playliked connect failed in guild {ctx.guild.id}: {type(exc).__name__}: {exc}", flush=True)
            is_to = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
            await self._send_v2(ctx, self._error_card(
                "Voice connection timed out — please retry in a few seconds."
                if is_to else "Cannot join your voice channel."
            ))
            return

        if saved_title and is_suspicious_artist_or_title(saved_artist or "", saved_title):
            best = await player.source_manager.find_best_match("", saved_title, (saved_dur or 0) * 1000, bypass_cache=True)
            tracks = [Track(
                title=best["title"], artist=best["artist"], duration=best["duration"],
                stream_url=best["stream_url"], webpage_url=best["webpage_url"],
                source_url=best["webpage_url"], requester=ctx.author,
                provider=best.get("provider", "YouTube Music"), thumbnail=best["thumbnail"],
            )] if best else await player.source_manager.resolve(url, ctx.author)
            if best:
                saved_title, saved_artist, saved_thumb = best["title"], best["artist"], best["thumbnail"]
        else:
            tracks = await player.source_manager.resolve(url, ctx.author)
        if not tracks:
            await self._send_v2(ctx, self._error_card("Could not resolve liked track."))
            return

        resolved_track = tracks[0]
        if saved_title:
            resolved_track.title = saved_title
        if saved_artist:
            resolved_track.artist = saved_artist
        if saved_thumb and not resolved_track.thumbnail:
            resolved_track.thumbnail = saved_thumb
        if saved_dur and not resolved_track.duration:
            resolved_track.duration = float(saved_dur)

        player._controller_ctx = ctx
        was_playing = player.is_actively_running()
        pos = 1 if not was_playing else len(player.queue) + 1
        await player.add_track(resolved_track)
        if was_playing:
            await self._send_v2(
                ctx, TrackAddedLayout(self, player, resolved_track, pos, ctx.author, color=await self._guild_color(ctx)), persistent_prefix=True
            )
        else:
            await self._send_v2(
                ctx,
                self._card(
                    f"{b_ico(b, 'like_on', '❤️')}  {b.symbol} STUDIO VAULT • NOW PLAYING",
                    f"**[{resolved_track.title}]({resolved_track.webpage_url})**\nby **{resolved_track.artist}** • `{resolved_track.format_duration()}`",
                    thumbnail=resolved_track.thumbnail or "",
                ),
            )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="clearliked", aliases=["cl"])
    async def clearliked(self, ctx: commands.Context):
        """Clear all of your saved Liked Songs."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        count = await db.clear_liked(ctx.author.id)
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'trash', '🗑️')}  {b.symbol} STUDIO VAULT • CLEARED",
                f"Purged **`{count}`** saved song(s) from your Liked Songs.",
            ),
        )

    @commands.hybrid_command(name="viewliked", aliases=["vl"])
    async def viewliked(self, ctx: commands.Context):
        """Browse, play, or remove your saved Liked Songs."""
        await ctx.defer(ephemeral=True)
        rows = await db.get_liked_songs(ctx.author.id)
        if not rows:
            await self._send_v2(ctx, self._error_card("You have no liked songs saved."))
            return
        await self._send_v2(
            ctx, LikedSongLayout(self, ctx, ctx.author.id, rows, color=await get_guild_color(self.brand, ctx.guild.id if ctx.guild else None)), persistent_prefix=True
        )

    @commands.hybrid_command(name="removelike", aliases=["unlike"])
    @app_commands.describe(number="Track number to remove (see /viewliked)")
    async def removelike(self, ctx: commands.Context, number: int):
        """Remove a saved song by its number in /viewliked."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        rows = await db.get_liked_songs(ctx.author.id)
        if not rows:
            await self._send_v2(ctx, self._error_card("You have no liked songs saved."))
            return
        if number < 1 or number > len(rows):
            await self._send_v2(
                ctx, self._error_card(f"Invalid number. You have {len(rows)} liked song(s).")
            )
            return
        url_to_remove, rem_title, rem_artist = rows[number - 1][0], rows[number - 1][1], rows[number - 1][2]
        remaining = await db.remove_liked(ctx.author.id, url_to_remove)
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'trash', '🗑️')}  {b.symbol} STUDIO VAULT • TRACK REMOVED",
                f"Removed **`#{number}`** — **{rem_title}** (`{rem_artist}`).\n-# Remaining in Vault: `{remaining} track(s)`",
            ),
        )
        await self._update_controller(ctx, player)

    def _seek_card(
        self, player: MusicPlayer, action_title: str, old_pos: float, new_pos: float
    ) -> StudioCardLayout:
        b = self.brand
        clk = b_ico(b, "clock", "⏱️")
        delta = new_pos - old_pos
        sign = "+" if delta >= 0 else "-"
        state_note = (
            "-# **Paused Hold:** Position locked — will resume from here when unpaused."
            if player.is_paused
            else f"-# **Live Stream:** Seeked seamlessly at `{b.pipeline}`."
        )
        col = getattr(player, "guild_accent_color", None) or self.brand.color
        return self._card(
            f"{clk}  {b.symbol} STUDIO TRANSPORT • {action_title}",
            f"**[{player.current.title}]({player.current.webpage_url})**\n"
            f"`{self._format_time(old_pos)}` ➔ **`{self._format_time(new_pos)}`** (`{sign}{int(abs(delta))}s`)\n\n"
            f"{player.get_progress_bar()}\n\n"
            f"{state_note}",
            color=col,
        )

    @commands.hybrid_command(name="seek")
    @app_commands.describe(
        timestamp="Position like '1:30', '+15' (forward), '-15' (rewind), or '90' seconds"
    )
    async def seek(self, ctx: commands.Context, *, timestamp: str):
        """Jump to a specific time in the song (e.g. 1:30 or +15)."""
        await ctx.defer(ephemeral=True)
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if player.current is None:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        ts = timestamp.strip()
        old_pos = player.get_position()
        duration = player.current.duration or 0
        if ts.startswith("+"):
            offset = self._parse_timestamp(ts[1:])
            if offset is None or offset < 0:
                await self._send_v2(ctx, self._error_card("Invalid relative offset."))
                return
            target = old_pos + offset
        elif ts.startswith("-"):
            offset = self._parse_timestamp(ts[1:])
            if offset is None or offset < 0:
                await self._send_v2(ctx, self._error_card("Invalid relative offset."))
                return
            target = max(0.0, old_pos - offset)
        else:
            target = self._parse_timestamp(ts)
            if target is None or target < 0:
                await self._send_v2(ctx, self._error_card("Invalid timestamp format."))
                return

        if duration > 0:
            target = min(target, duration)
        target = max(0.0, target)
        player.seek(target)
        await self._send_v2(ctx, self._seek_card(player, "TIME SEEK", old_pos, target))
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="forward", aliases=["fwd", ">>"])
    @app_commands.describe(seconds="Seconds to fast-forward (default 10)")
    async def forward(self, ctx: commands.Context, seconds: int = 10):
        """Fast-forward the current track by N seconds."""
        await ctx.defer(ephemeral=True)
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if player.current is None:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        seconds = max(0, seconds)
        duration = player.current.duration or 0
        old_pos = player.get_position()
        target = min(old_pos + seconds, duration) if duration > 0 else old_pos + seconds
        player.seek(target)
        await self._send_v2(
            ctx, self._seek_card(player, f"FAST-FORWARD (+{seconds}S)", old_pos, target)
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="rewind", aliases=["rw", "<<"])
    @app_commands.describe(seconds="Seconds to rewind (default 10)")
    async def rewind(self, ctx: commands.Context, seconds: int = 10):
        """Rewind the current track by N seconds."""
        await ctx.defer(ephemeral=True)
        player = get_player(self.bot, ctx.guild.id)
        if not await self._require_control(ctx, player):
            return
        if player.current is None:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        seconds = max(0, seconds)
        old_pos = player.get_position()
        target = max(0.0, old_pos - seconds)
        player.seek(target)
        await self._send_v2(
            ctx, self._seek_card(player, f"REWIND (-{seconds}S)", old_pos, target)
        )
        await self._update_controller(ctx, player)

    @commands.hybrid_command(name="grab")
    async def grab(self, ctx: commands.Context):
        """Send the current song & Spotify link to your DMs."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        player = get_player(self.bot, ctx.guild.id)
        track = player.current
        if not track:
            await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
            return
        spotify_url = (
            f"https://open.spotify.com/search/"
            f"{urllib.parse.quote(track.title)}%20"
            f"{urllib.parse.quote(track.artist)}"
        )
        col = await self._guild_color(ctx)
        dm_card = self._card(
            f"{b_ico(b, 'like_on', '❤️')}  {b.symbol} {b.name} • SAVED STUDIO TRACK",
            f"## [{track.title}]({track.webpage_url})\n"
            f"by **{track.artist}**\n\n"
            f"-# {b_ico(b, 'clock', '⏱️')} `{track.format_duration()}`  •  {b_ico(b, 'dsp', '🎛️')} `{b.pipeline}`",
            thumbnail=track.thumbnail or "",
            banner=getattr(b, "banner_url", ""),
            link_buttons=[("Open Stream", track.webpage_url), ("Open in Spotify", spotify_url)],
            color=col,
        )
        try:
            await ctx.author.send(view=dm_card)
        except discord.Forbidden:
            await self._send_v2(
                ctx, self._error_card("Could not DM you. Check your privacy settings.")
            )
            return
        await self._send_v2(
            ctx,
            self._card(
                f"{b_ico(b, 'play', '▶️')}  {b.symbol} STUDIO DISPATCH • SENT TO DM",
                f"Dispatched **{track.title}** card & links to your DMs.",
                color=col,
            ),
        )


    @commands.hybrid_command(name="sleep", aliases=["timer", "sleeptimer"])
    @app_commands.describe(minutes="Minutes until smooth fade-out and disconnect (1-240)")
    async def sleep_cmd(self, ctx: commands.Context, minutes: int):
        """Set a sleep timer that smoothly fades volume out before disconnecting."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        if minutes < 1 or minutes > 240:
            return await self._send_v2(ctx, self._error_card("Enter a timer between 1 and 240 minutes."))
        player = get_player(self.bot, ctx.guild.id)
        if not player.current:
            return await self._send_v2(ctx, self._error_card("Nothing is currently playing."))
        if not await self._require_control(ctx, player):
            return

        old_task = getattr(player, "_sleep_task", None)
        if old_task and not old_task.done():
            old_task.cancel()

        async def _fade_and_stop():
            try:
                await asyncio.sleep(max(1, minutes * 60 - 10))
                start_vol = player.volume
                for step in range(10, 0, -1):
                    await player.set_volume(start_vol * (step / 10.0))
                    await asyncio.sleep(1.0)
                await player.stop(reason="sleep_timer")
                player.volume = start_vol
            except asyncio.CancelledError:
                pass

        player._sleep_task = asyncio.create_task(_fade_and_stop())
        await self._send_v2(ctx, self._card(
            f"{b_ico(b, 'clock', '*')}  {b.symbol} SLEEP TIMER ARMED",
            f"Playback will fade out and disconnect in **{minutes} minute(s)**.",
        ))

    @commands.hybrid_command(name="export")
    @app_commands.describe(source="Export current queue or your liked vault")
    @app_commands.choices(source=[
        app_commands.Choice(name="Active Queue", value="queue"),
        app_commands.Choice(name="My Liked Songs", value="liked"),
    ])
    async def export_cmd(self, ctx: commands.Context, source: str = "queue"):
        """Export your queue or liked songs as a shareable JSON file."""
        await ctx.defer(ephemeral=True)
        import io
        ok_cd, rem = check_cooldown("export", ctx.author.id, 5.0)
        if not ok_cd:
            return await self._send_v2(ctx, self._error_card(f"Wait `{rem}s` before exporting again."))
        src_key = (source or "queue").strip().lower()
        if src_key not in ("queue", "liked"):
            return await self._send_v2(ctx, self._error_card("Choose `queue` or `liked`."))
        if src_key == "liked":
            rows = await db.get_liked_songs(ctx.author.id)
            items = [{"title": r[1], "artist": r[2], "url": r[0], "duration": r[3]} for r in rows]
            fname = "sounddeck-liked.json"
        else:
            p = get_player(self.bot, ctx.guild.id)
            all_t = ([p.current] if p.current else []) + list(p.queue)
            items = [{"title": t.title, "artist": t.artist, "url": t.webpage_url, "duration": t.duration} for t in all_t]
            fname = "sounddeck-queue.json"
        if not items:
            return await self._send_v2(ctx, self._error_card("Nothing to export."))
        buf = io.BytesIO(json.dumps({"format": "sounddeck-v1", "tracks": items}, indent=2).encode("utf-8"))
        file = discord.File(buf, filename=fname)
        if ctx.interaction:
            await ctx.send(file=file, ephemeral=True)
        else:
            await ctx.send(file=file, delete_after=30)

    @commands.hybrid_command(name="wrapped")
    @app_commands.describe(scope="View your personal stats or this server's stats")
    @app_commands.choices(scope=[
        app_commands.Choice(name="My Wrapped", value="me"),
        app_commands.Choice(name="Server Wrapped", value="server"),
    ])
    async def wrapped_cmd(self, ctx: commands.Context, scope: str = "me"):
        """See your top artists, top tracks, and total hours listened."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        sc_key = (scope or "me").strip().lower()
        if sc_key not in ("me", "server"):
            return await self._send_v2(ctx, self._error_card("Choose `me` or `server`."))
        uid = ctx.author.id if sc_key == "me" else None
        st = await db.get_wrapped_stats(ctx.guild.id, user_id=uid, days=365)
        if st["total_plays"] == 0:
            return await self._send_v2(ctx, self._error_card("No listening history recorded yet."))
        hrs = st["total_seconds"] / 3600.0
        a_lines = "\n".join(f"`#{i}` **{a}** (`{c}x`)" for i, (a, c) in enumerate(st["top_artists"], 1)) or "`-`"
        t_lines = "\n".join(f"`#{i}` **{t[:34]}** - *{a[:18]}* (`{c}x`)" for i, (t, a, c) in enumerate(st["top_tracks"], 1)) or "`-`"
        label = ctx.author.display_name.upper() if sc_key == "me" else ctx.guild.name.upper()
        await self._send_v2(ctx, self._card(
            f"{b_ico(b, 'fire', '*')}  {b.symbol} SOUNDDECK WRAPPED • {label}",
            f"**Total Plays:** `{st['total_plays']}`  |  **Time Listened:** `{hrs:.1f} hrs`\n\n**Top Artists**\n{a_lines}\n\n**Top Tracks**\n{t_lines}",
        ))


    @commands.hybrid_command(name="import", aliases=["loadplaylist"])
    @app_commands.describe(file="Upload a SoundDeck .json export, .m3u8, or .txt tracklist (max 2 MB)")
    async def import_cmd(self, ctx: commands.Context, file: discord.Attachment):
        """Import a saved queue or liked-songs file (.json / .m3u8 / .txt)."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        if not ctx.author.voice or not ctx.author.voice.channel:
            return await self._send_v2(ctx, self._error_card("Join a voice channel first!"))
        if file.size > 2 * 1024 * 1024:
            return await self._send_v2(ctx, self._error_card("File too large (max 2 MB)."))
        try:
            raw = await file.read()
            import os as _os
            max_q = int(_os.environ.get("MAX_QUEUE_SIZE", 100))
            entries = parse_import_payload(file.filename, raw, max_tracks=max_q)
        except Exception as exc:
            return await self._send_v2(ctx, self._error_card(f"Could not parse file: `{exc}`"))
        if not await self._check_request_channel(ctx):
            return
        ok_cd, rem = check_cooldown("import", ctx.author.id, 10.0)
        if not ok_cd:
            return await self._send_v2(ctx, self._error_card(f"Wait `{rem}s` before importing again."))
        if not entries:
            return await self._send_v2(ctx, self._error_card("No valid tracks found in that file."))

        player = get_player(self.bot, ctx.guild.id)
        if player.is_actively_running() and not await self._require_control(ctx, player):
            return
        await player.apply_guild_settings()
        try:
            await player.connect(ctx.author.voice.channel)
        except (discord.Forbidden, discord.HTTPException, TimeoutError, asyncio.TimeoutError, discord.ClientException) as exc:
            print(f"[voice] /import connect failed in guild {ctx.guild.id}: {type(exc).__name__}: {exc}", flush=True)
            is_to = isinstance(exc, (TimeoutError, asyncio.TimeoutError))
            return await self._send_v2(ctx, self._error_card(
                "Voice connection timed out — please retry in a few seconds."
                if is_to else "Cannot join your voice channel."
            ))
        tracks = [
            Track(
                title=e["title"] or "Unknown Title",
                artist=e["artist"] or "Unknown Artist",
                duration=float(e["duration"] or 0),
                stream_url="",
                webpage_url=e["url"],
                source_url=e["url"] or f"{e['artist']} - {e['title']}",
                requester=ctx.author,
                provider="Import",
                thumbnail="",
            )
            for e in entries
        ]
        was_active = player.is_actively_running()
        player.enqueue_many(tracks)
        player._controller_ctx = ctx
        if not was_active:
            player._swap_banner_next = True
            player.current = None
            await player.play_next()
        await self._update_controller(ctx, player)
        await self._send_v2(ctx, self._card(
            f"{b_ico(b, 'queue', '*')}  {b.symbol} PLAYLIST IMPORTED",
            f"Loaded **{len(tracks)}** track(s) from `{file.filename}`.",
        ))

    # ── Event Listeners ───────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_track_end(self, player: MusicPlayer):
        if not player.controller_message or not player.current or not player._controller_ctx:
            return
        layout = await self._build_control_layout(player, player._controller_ctx)
        bf = build_banner_file(self.brand, player, player.is_paused)
        try:
            if bf:
                await player.controller_message.edit(view=layout, attachments=[bf])
            else:
                await player.controller_message.edit(view=layout)
        except discord.HTTPException as exc:
            print(f"[ui] on_track_end edit warning: {exc}", flush=True)
            try:
                await player.controller_message.delete()
            except discord.HTTPException:
                pass
            player.controller_message = None

    @commands.Cog.listener()
    async def on_queue_finished(self, player: MusicPlayer):
        player._cancel_progress_task()
        if not player.controller_message or not player._controller_ctx:
            return
        layout = QueueFinishedLayout(self, player, player._controller_ctx)
        bf = build_banner_file(self.brand, player, True)
        try:
            if bf:
                await player.controller_message.edit(view=layout, attachments=[bf])
            else:
                await player.controller_message.edit(view=layout)
            print(f"[ui] Guild {player.guild_id}: Queue Finished card rendered (msg={player.controller_message.id}).", flush=True)
        except discord.NotFound:
            player.controller_message = None
            player.controller_channel = None
        except discord.HTTPException as exc:
            print(f"[ui] on_queue_finished edit warning: {exc}", flush=True)

    async def _voice_watchdog_loop(self):
        await self.bot.wait_until_ready()
        try:
            while not self.bot.is_closed():
                await asyncio.sleep(15)
                try:
                    await self._sweep_voice_and_players()
                except Exception as exc:
                    print(f"[watchdog] Sweep warning: {exc}", flush=True)
        except asyncio.CancelledError:
            pass

    async def _sweep_voice_and_players(self):
        now = time.time()
        players = getattr(self.bot, "_players", {})

        for gid, player in list(players.items()):
            if getattr(player, "_disconnecting", False):
                continue
            try:
                gs = await db.get_guild_settings(gid)
                always_247 = bool(gs.get("always_on_247", False))
                timeout_s = max(30, int(gs.get("idle_timeout") or IDLE_TIMEOUT_SECONDS))
            except Exception:
                always_247 = bool(getattr(player, "always_on_247", False))
                timeout_s = max(30, int(getattr(player, "_idle_timeout", IDLE_TIMEOUT_SECONDS)))

            player.always_on_247 = always_247
            player._idle_timeout = timeout_s
            vc = player._get_voice_client()
            chan = getattr(vc, "channel", None) if vc is not None else None

            if vc is not None and chan is not None:
                player._orphaned_since = None
                humans = [m for m in chan.members if not m.bot]
                if len(humans) == 0:
                    if player._empty_since is None:
                        player._empty_since = now
                    if not player.is_paused and not player._starting_playback and player.current is not None:
                        allowed = set(getattr(player, "_auto_pause_user_ids", set()))
                        if getattr(player.current, "requester", None):
                            allowed.add(player.current.requester.id)
                        await player.pause(auto=True, allowed_users=allowed)
                        player._swap_banner_next = True
                        if player._controller_ctx:
                            await self._update_controller(player._controller_ctx, player)
                    if not always_247 and (now - player._empty_since >= timeout_s):
                        print(f"[watchdog] Guild {gid}: empty VC for {timeout_s}s -> disconnecting.", flush=True)
                        await player.disconnect(reason="watchdog_empty_vc")
                        continue
                else:
                    player._empty_since = None

                if (
                    not always_247
                    and player.current is None
                    and not player.queue
                    and not player.is_playing()
                    and not player.is_paused
                    and not player._starting_playback
                ):
                    if player._idle_since is None:
                        player._idle_since = now
                    if now - player._idle_since >= timeout_s:
                        print(f"[watchdog] Guild {gid}: idle/Queue Finished for {timeout_s}s -> disconnecting.", flush=True)
                        await player.disconnect(reason="watchdog_idle_qf")
                        continue
            else:
                player._empty_since = None
                if player.current is not None and not player._starting_playback:
                    if player._orphaned_since is None:
                        player._orphaned_since = now
                    elif now - player._orphaned_since >= 30:
                        print(f"[watchdog] Guild {gid}: orphaned active track (vc=None >30s) -> cleaning up.", flush=True)
                        await player.disconnect(reason="watchdog_orphan_active")
                        continue
                elif player.current is None and player.controller_message is not None:
                    if player._idle_since is None:
                        player._idle_since = now
                    if not always_247 and (now - player._idle_since >= timeout_s):
                        print(f"[watchdog] Guild {gid}: orphan Queue Finished card (vc=None) -> deleting.", flush=True)
                        await player.disconnect(reason="watchdog_orphan_qf")
                        continue
                else:
                    player._orphaned_since = None

        seen_vc_guilds: set[int] = set()
        for guild in list(self.bot.guilds):
            vc = guild.voice_client
            if vc is None or guild.id in players:
                continue
            seen_vc_guilds.add(guild.id)
            chan = getattr(vc, "channel", None)
            if chan is None:
                continue
            humans = [m for m in chan.members if not m.bot]
            if len(humans) == 0:
                try:
                    gs = await db.get_guild_settings(guild.id)
                    if bool(gs.get("always_on_247", False)):
                        self._orphan_vc_since.pop(guild.id, None)
                        continue
                    timeout_s = max(30, int(gs.get("idle_timeout") or IDLE_TIMEOUT_SECONDS))
                except Exception:
                    timeout_s = IDLE_TIMEOUT_SECONDS
                since = self._orphan_vc_since.setdefault(guild.id, now)
                if now - since >= timeout_s:
                    print(f"[watchdog] Guild {guild.id}: unmanaged empty VC for {timeout_s}s -> disconnecting.", flush=True)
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
                    self._orphan_vc_since.pop(guild.id, None)
            else:
                self._orphan_vc_since.pop(guild.id, None)
        for gid in list(self._orphan_vc_since):
            if gid not in seen_vc_guilds:
                self._orphan_vc_since.pop(gid, None)

    @commands.Cog.listener()
    async def on_voice_state_update(
        self,
        member: discord.Member,
        before: discord.VoiceState,
        after: discord.VoiceState,
    ):
        if member.id == self.bot.user.id:
            if before.channel is not None and after.channel is None:
                try:
                    await asyncio.wait_for(before.channel.edit(status=None), timeout=5.0)
                except Exception:
                    pass
                player = getattr(self.bot, "_players", {}).get(before.channel.guild.id)
                if player:
                    if player.current is None and player.controller_message is not None:
                        print(f"[voice] Guild {before.channel.guild.id}: bot left VC on Queue Finished -> keeping card until idle timeout.", flush=True)
                        timer = player.empty_channel_timer
                        if timer and timer is not asyncio.current_task() and not timer.done():
                            timer.cancel()
                        player.empty_channel_timer = None
                        player._empty_since = None
                        if player._idle_since is None:
                            player._idle_since = time.time()
                        if player._idle_task is None or player._idle_task.done():
                            player._idle_task = asyncio.create_task(player._idle_check())
                    else:
                        await player.stop(reason="bot_vc_left")
            elif before.channel is not None and after.channel is not None and before.channel.id != after.channel.id:
                try:
                    await asyncio.wait_for(before.channel.edit(status=None), timeout=5.0)
                except Exception:
                    pass
                player = getattr(self.bot, "_players", {}).get(after.channel.guild.id)
                if player and player.current:
                    asyncio.create_task(player._push_vc_status_reliably(player.current, paused=player.is_paused))
            return

        if member.bot:
            return

        player = getattr(self.bot, "_players", {}).get(member.guild.id)
        if player is None:
            return
        vc = player._get_voice_client()
        if vc is None or not getattr(vc, "channel", None):
            return

        bot_chan = vc.channel
        before_id = before.channel.id if before.channel else None
        after_id = after.channel.id if after.channel else None

        if before_id == bot_chan.id and after_id != bot_chan.id:
            humans = [m for m in bot_chan.members if not m.bot]
            if len(humans) == 0:
                player._empty_since = time.time()
                try:
                    gs = await db.get_guild_settings(member.guild.id)
                    always_247 = bool(gs.get("always_on_247", False))
                    player.always_on_247 = always_247
                    player._idle_timeout = max(30, int(gs.get("idle_timeout") or IDLE_TIMEOUT_SECONDS))
                except Exception:
                    always_247 = bool(getattr(player, "always_on_247", False))

                timer = player.empty_channel_timer
                if timer and timer is not asyncio.current_task() and not timer.done():
                    timer.cancel()
                player.empty_channel_timer = None
                if not always_247:
                    player.empty_channel_timer = asyncio.create_task(
                        self._empty_channel_grace(player, bot_chan)
                    )

                if not player.is_paused and player.current is not None:
                    allowed = {member.id}
                    if getattr(player.current, "requester", None):
                        allowed.add(player.current.requester.id)
                    await player.pause(auto=True, allowed_users=allowed)
                    player._swap_banner_next = True
                    if player._controller_ctx:
                        await self._update_controller(player._controller_ctx, player)

        elif after_id == bot_chan.id and before_id != bot_chan.id:
            player._empty_since = None
            timer = player.empty_channel_timer
            if timer and timer is not asyncio.current_task() and not timer.done():
                timer.cancel()
            player.empty_channel_timer = None

            if player.is_paused and getattr(player, "auto_paused", False):
                allowed_users = getattr(player, "_auto_pause_user_ids", set())
                if member.id in allowed_users:
                    await player.resume()
                    player._swap_banner_next = True
                    if player._controller_ctx:
                        await self._update_controller(player._controller_ctx, player)

    async def _empty_channel_grace(self, player: MusicPlayer, channel: discord.VoiceChannel):
        try:
            try:
                gs = await db.get_guild_settings(player.guild_id)
                timeout_s = max(30, int(gs.get("idle_timeout") or IDLE_TIMEOUT_SECONDS))
            except Exception:
                timeout_s = max(30, int(getattr(player, "_idle_timeout", IDLE_TIMEOUT_SECONDS)))
            await asyncio.sleep(timeout_s)
            if getattr(player, "_disconnecting", False):
                return
            vc = player._get_voice_client()
            if vc is not None and getattr(vc, "channel", None) is not None and vc.channel.id == channel.id:
                humans = [m for m in vc.channel.members if not m.bot]
                try:
                    gs = await db.get_guild_settings(player.guild_id)
                    always_247 = bool(gs.get("always_on_247", False))
                except Exception:
                    always_247 = bool(getattr(player, "always_on_247", False))
                if len(humans) == 0 and not always_247:
                    print(f"[timer] Guild {player.guild_id}: empty VC grace ({timeout_s}s) expired -> disconnecting.", flush=True)
                    await player.disconnect(reason="empty_vc_grace")
            elif vc is None and player.controller_message is not None and player.current is None:
                try:
                    gs = await db.get_guild_settings(player.guild_id)
                    always_247 = bool(gs.get("always_on_247", False))
                except Exception:
                    always_247 = bool(getattr(player, "always_on_247", False))
                idle_ref = player._idle_since if player._idle_since is not None else time.time()
                if not always_247 and (time.time() - idle_ref >= timeout_s):
                    print(f"[timer] Guild {player.guild_id}: empty VC grace (vc=None, idle>={timeout_s}s) -> deleting QF card.", flush=True)
                    await player.disconnect(reason="empty_vc_grace_vc_none")
        except asyncio.CancelledError:
            pass
        finally:
            if getattr(player, "empty_channel_timer", None) is asyncio.current_task():
                player.empty_channel_timer = None

    @commands.Cog.listener()
    async def on_ready(self):
        await db.init()

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if not message.guild or message.author.id == self.bot.user.id:
            return
        try:
            if (await self.bot.get_context(message)).valid:
                return
        except Exception:
            pass

        player = getattr(self.bot, "_players", {}).get(message.guild.id)
        if not player or not player.controller_message or not player.controller_channel:
            return
        if message.channel.id != player.controller_channel:
            return
        try:
            if message.channel.last_message_id == player.controller_message.id:
                return
        except Exception:
            pass

        now = time.time()
        if now - getattr(player, "_last_sticky_repost", 0.0) < 4.0:
            return

        lock = getattr(player, "_controller_lock", None)
        if lock is None:
            player._controller_lock = asyncio.Lock()
            lock = player._controller_lock

        async with lock:
            if time.time() - getattr(player, "_last_sticky_repost", 0.0) < 4.0:
                return
            player._last_sticky_repost = time.time()
            ctx = player._controller_ctx
            if ctx and player.current and player.controller_message:
                try:
                    await player.controller_message.delete()
                except discord.HTTPException:
                    pass
                layout = await self._build_control_layout(player, ctx)
                try:
                    bf = build_banner_file(self.brand, player, player.is_paused)
                    msg = await ctx.channel.send(view=layout, file=bf) if bf else await ctx.channel.send(view=layout)
                    player.controller_message = msg
                    player.controller_channel = msg.channel.id
                except discord.HTTPException:
                    pass


async def setup(bot):
    """Register MusicCog with the bot."""
    await bot.add_cog(MusicCog(bot))
