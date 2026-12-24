"""
Components V2 Studio OS UI Library (utils/player_ui.py) — Powered by cv2-audio-deck
"""

import os
import time
import discord
from discord import ui

from cv2_audio_deck import (
    AudioDeckView,
    DSPPreset,
    DeckCard,
    DeckState,
    DeckTheme,
    QueueFinishedCard,
    build_banner_file as _cv2_build_banner_file,
    generate_color_pack,
    resolve_banner_media as _cv2_resolve_banner_media,
)
from utils.config import get_guild_themed_icon
from utils.database import db
from utils.permissions import check_control_access
from utils.audio_source import Track, DSP_PRESETS, get_dsp_info, is_suspicious_artist_or_title
from utils.player import MusicPlayer
from utils.lavalink_player import get_backend_player as get_player

_ASSETS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")


def b_ico(brand, key: str, fallback: str = "") -> str:
    if brand is not None and hasattr(brand, "emoji"):
        val = brand.emoji(key, fallback)
        if val:
            return val
    return fallback


def ui_ico(brand, key: str, fallback: str):
    raw = b_ico(brand, key, fallback)
    if not raw:
        return fallback
    text = raw.strip()
    if text.startswith("<") and text.endswith(">"):
        try:
            return discord.PartialEmoji.from_str(text)
        except Exception:
            return fallback
    return text


def _to_deck_theme(brand, player=None, color: discord.Color | None = None) -> DeckTheme:
    g_col = color or (getattr(player, "guild_accent_color", None) if player else None) or brand.color
    hx = f"#{g_col.value:06X}"
    err_hx = f"#{brand.error_color.value:06X}"
    emojis = dict(getattr(brand, "_emojis", {}))
    if player is not None:
        g_emojis = getattr(player, "guild_emojis", {})
        for k in ("eq_live", "knob", "loading"):
            val = g_emojis.get(k) or get_guild_themed_icon(getattr(player, "bot", None), player.guild_id, k, accent_hex=(getattr(player, "guild_accent_hex", "") or ""))
            if val:
                emojis[k] = val
    return DeckTheme(
        name=brand.name,
        footer=brand.footer,
        symbol=brand.symbol,
        hex_color=hx,
        error_hex=err_hx,
        asset_theme=getattr(brand, "asset_theme", "sounddeck"),
        pipeline_label=brand.pipeline,
        bar_fill=getattr(brand, "bar_fill", "━"),
        bar_empty=getattr(brand, "bar_empty", "─"),
        banner_url=getattr(brand, "banner_url", ""),
        paused_banner_url=getattr(brand, "paused_banner_url", ""),
        emojis=emojis,
    )


def resolve_banner_media(brand, player, is_paused: bool) -> tuple[str, str]:
    hx = getattr(player, "guild_accent_hex", "") if player else ""
    if hx and is_paused:
        gp = os.path.join(_ASSETS_DIR, "guilds", f"paused-{hx}.png")
        if not os.path.isfile(gp):
            try:
                generate_color_pack(hx, os.path.join(_ASSETS_DIR, "guilds"))
            except Exception:
                pass
    return _cv2_resolve_banner_media(_to_deck_theme(brand, player), assets_dir=_ASSETS_DIR, guild_hex=hx, is_paused=is_paused)


def build_banner_file(brand, player, is_paused: bool) -> discord.File | None:
    hx = getattr(player, "guild_accent_hex", "") if player else ""
    if hx and is_paused:
        gp = os.path.join(_ASSETS_DIR, "guilds", f"paused-{hx}.png")
        if not os.path.isfile(gp):
            try:
                generate_color_pack(hx, os.path.join(_ASSETS_DIR, "guilds"))
            except Exception:
                pass
    return _cv2_build_banner_file(_to_deck_theme(brand, player), assets_dir=_ASSETS_DIR, guild_hex=hx, is_paused=is_paused)


class _CBButton(ui.Button):
    def __init__(self, callback_fn, **kwargs):
        super().__init__(**kwargs)
        self._cb = callback_fn

    async def callback(self, interaction: discord.Interaction):
        await self._cb(interaction, self)


class _CBSelect(ui.Select):
    def __init__(self, callback_fn, **kwargs):
        super().__init__(**kwargs)
        self._cb = callback_fn

    async def callback(self, interaction: discord.Interaction):
        await self._cb(interaction, self)


class StudioCardLayout(DeckCard):
    """Unified Components V2 Container powered by cv2_audio_deck.DeckCard."""

    def __init__(self, brand, title: str, body: str, *, color: discord.Color | None = None, thumbnail: str = "", banner: str = "", footer: str | None = None, link_buttons: list[tuple[str, str]] | None = None):
        super().__init__(_to_deck_theme(brand, color=color), title, body, color=color, thumbnail=thumbnail, banner=banner, footer=footer, link_buttons=link_buttons)


class TrackAddedLayout(ui.LayoutView):
    def __init__(self, cog, player: MusicPlayer, track: Track, pos: int, requester, color: discord.Color | None = None):
        super().__init__(timeout=120)
        self.cog = cog
        self.player = player
        self.track = track
        self.pos = pos
        self.requester = requester
        self.accent_color = color or getattr(player, "guild_accent_color", None) or cog.brand.color
        self._build_initial()

    @property
    def brand(self):
        return self.cog.brand

    def _build_initial(self):
        self.clear_items()
        b, t = self.brand, self.track
        q_ico, clk, usr = b_ico(b, "queue", "📋"), b_ico(b, "clock", "⏱️"), b_ico(b, "user", "👤")
        body = f"**[{t.title}]({t.webpage_url})**\nby **{t.artist}**\n\n-# {q_ico} Slot: `#{self.pos}`  •  {clk} `{t.format_duration()}`  •  {usr} {self.requester.mention}"
        children: list = [ui.TextDisplay(f"### {q_ico}  {b.symbol} STUDIO QUEUE • TRACK ADDED"), ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small)]
        if t.thumbnail:
            children.append(ui.Section(ui.TextDisplay(body), accessory=ui.Thumbnail(media=t.thumbnail)))
        else:
            children.append(ui.TextDisplay(body))
        children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
        children.append(ui.ActionRow(
            _CBButton(self._on_play_now, emoji=ui_ico(b, "play", "▶️"), label="Play Now", style=discord.ButtonStyle.success),
            _CBButton(self._on_remove, emoji=ui_ico(b, "trash", "🗑️"), label="Remove", style=discord.ButtonStyle.danger),
        ))
        children.append(ui.TextDisplay(f"-# {b.footer}"))
        self.add_item(ui.Container(*children, accent_colour=self.accent_color))

    async def _on_play_now(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        for i, t in enumerate(self.player.queue):
            if t.webpage_url == self.track.webpage_url:
                self.player.queue.pop(i)
                break
        await self.player.play_now(self.track)
        b = self.brand
        done = StudioCardLayout(b, f"{b_ico(b, 'play', '▶️')}  {b.symbol} BUMPED TO NOW PLAYING", f"**[{self.track.title}]({self.track.webpage_url})**\nby **{self.track.artist}** • `{self.track.format_duration()}`", color=self.accent_color, thumbnail=self.track.thumbnail or "")
        try:
            await interaction.edit_original_response(view=done)
        except discord.HTTPException:
            pass
        if self.player._controller_ctx:
            await self.cog._update_controller(self.player._controller_ctx, self.player)

    async def _on_remove(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        url = self.track.webpage_url
        removed = False
        for i, t in enumerate(self.player.queue):
            if t.webpage_url == url:
                self.player.queue.pop(i)
                removed = True
                break
        b = self.brand
        desc = f"Removed **[{self.track.title}]({url})** from the upcoming queue." if removed else f"**{self.track.title}** is no longer in the queue."
        done = StudioCardLayout(b, f"{b_ico(b, 'trash', '🗑️')}  {b.symbol} STUDIO QUEUE", desc, color=self.accent_color)
        try:
            await interaction.edit_original_response(view=done)
        except discord.HTTPException:
            pass
        if self.player._controller_ctx:
            await self.cog._update_controller(self.player._controller_ctx, self.player)


class LikeReceiptLayout(ui.LayoutView):
    def __init__(self, cog, ctx, user_id: int, track: Track, now_liked: bool, total_likes: int, color: discord.Color | None = None):
        super().__init__(timeout=180)
        self.cog, self.ctx, self.user_id = cog, ctx, user_id
        self.accent_color = color or cog.brand.color
        b = cog.brand
        ico = b_ico(b, "like_on", "❤️") if now_liked else b_ico(b, "like_off", "🤍")
        st = f"{ico}  {b.symbol} SAVED TO YOUR VAULT" if now_liked else f"{ico}  {b.symbol} REMOVED FROM YOUR VAULT"
        body = f"**[{track.title}]({track.webpage_url})**\nby **{track.artist}**\n\n-# {'Added' if now_liked else 'Removed'} in **your personal** Liked Songs • Vault Total: `{total_likes} track(s)`"
        children: list = [ui.TextDisplay(f"### {st}"), ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small)]
        if track.thumbnail:
            children.append(ui.Section(ui.TextDisplay(body), accessory=ui.Thumbnail(media=track.thumbnail)))
        else:
            children.append(ui.TextDisplay(body))
        children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
        children.append(ui.ActionRow(_CBButton(self._on_open_vault, emoji=ui_ico(b, "like_on", "❤️"), label="Open My Vault", style=discord.ButtonStyle.secondary)))
        children.append(ui.TextDisplay(f"-# Only visible to you • {b.footer}"))
        self.add_item(ui.Container(*children, accent_colour=self.accent_color))

    async def _on_open_vault(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        rows = await db.get_liked_songs(interaction.user.id)
        await interaction.followup.send(view=LikedSongLayout(self.cog, self.ctx, interaction.user.id, rows, color=self.accent_color), ephemeral=True)


class StudioPlayerLayout(AudioDeckView):
    """SoundDeck Hardware Deck wrapping cv2_audio_deck.AudioDeckView with DJ guards & backend hooks."""

    def __init__(self, cog, player: MusicPlayer, ctx, is_liked: bool = False, like_count: int = 0):
        self.cog = cog
        self.player = player
        self.ctx = ctx
        self.like_count = max(int(like_count or 0), 1 if is_liked else 0)
        th, st = self._build_theme_and_state()
        super().__init__(theme=th, state=st, on_action=self._dispatch_action, assets_dir=_ASSETS_DIR, timeout=None)

    @property
    def brand(self):
        return self.cog.brand

    def _build_theme_and_state(self) -> tuple[DeckTheme, DeckState]:
        b, p, track = self.brand, self.player, self.player.current
        th = _to_deck_theme(b, p)
        if track is None:
            return th, DeckState(title="Idle")
        dsp_name, _, _, _ = get_dsp_info(p.dsp_mode)
        req_m = track.requester.mention if getattr(track, "requester", None) else (self.ctx.author.mention if self.ctx else "`Autoplay`")
        nxt = p.queue[0] if p.queue else None
        presets = [DSPPreset(k, v[0], v[1]) for k, v in DSP_PRESETS.items()]
        st = DeckState(
            title=track.title,
            artist=track.artist,
            url=track.webpage_url,
            thumbnail=track.thumbnail or (self.ctx.me.display_avatar.url if (self.ctx and self.ctx.me) else ""),
            duration=float(track.duration or 0),
            position=p.get_position(),
            is_paused=p.is_paused,
            volume_pct=round(p.volume * 100),
            queue_length=len(p.queue),
            loop_mode=p.loop_mode,
            autoplay=p.autoplay,
            like_count=self.like_count,
            requester_mention=req_m,
            dsp_mode=p.dsp_mode,
            dsp_label=dsp_name,
            up_next_title=(nxt.title if nxt else ""),
            up_next_artist=(nxt.artist if nxt else ""),
            up_next_url=(nxt.webpage_url if nxt else ""),
            up_next_duration=(float(nxt.duration or 0) if nxt else 0.0),
            anim_tick=p._anim_tick,
            guild_hex=getattr(p, "guild_accent_hex", ""),
            dsp_presets=presets,
        )
        return th, st

    def rebuild(self):
        self.theme, self.state = self._build_theme_and_state()
        if self.player.current is None:
            self.clear_items()
            self.add_item(ui.Container(ui.TextDisplay(f"### {self.brand.symbol} STUDIO IDLE\nNo track currently playing."), accent_colour=self.theme.color))
            return
        super().rebuild()

    async def _guard(self, interaction: discord.Interaction) -> bool:
        gid = interaction.guild.id if interaction.guild else self.player.guild_id
        ok, reason = await check_control_access(gid, interaction.user, self.player)
        if not ok:
            await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} ACCESS DENIED", reason, color=self.brand.error_color), ephemeral=True)
            return False
        return True

    async def _instant_edit(self, interaction: discord.Interaction, swap_banner: bool = False):
        self.player._last_ui_interaction = time.time()
        self.rebuild()
        kwargs = {"view": self}
        if swap_banner:
            bf = build_banner_file(self.brand, self.player, self.player.is_paused)
            if bf is not None:
                kwargs["attachments"] = [bf]
        try:
            if not interaction.response.is_done():
                await interaction.response.edit_message(**kwargs)
            else:
                await interaction.message.edit(**kwargs)
        except discord.HTTPException:
            pass

    async def _dispatch_action(self, interaction: discord.Interaction, action: str, value):
        p = self.player
        g_col = getattr(p, "guild_accent_color", None) or self.brand.color
        if action in ("prev", "pause_resume", "skip", "stop", "loop", "shuffle", "autoplay", "dsp"):
            if not await self._guard(interaction):
                return
        if action == "prev":
            p._last_ui_interaction = time.time()
            if len(p.history) >= 1:
                await interaction.response.defer()
                prev_t = p.history.pop()
                if p.current:
                    p.queue.insert(0, p.current)
                p.queue.insert(0, prev_t)
                p.current = None
                vc = p._get_voice_client()
                if vc and (p._vc_is_playing(vc) or p.is_paused):
                    await p._vc_stop(vc)
                else:
                    await p.play_next()
                await self._instant_edit(interaction)
            elif p.current:
                p.seek(0.0)
                await self._instant_edit(interaction)
            else:
                await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "No previous track in history.", color=self.brand.error_color), ephemeral=True)
        elif action == "pause_resume":
            if p.is_paused:
                await p.resume()
                await self._instant_edit(interaction, swap_banner=True)
            elif p.is_playing():
                await p.pause()
                await self._instant_edit(interaction, swap_banner=True)
            else:
                await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Nothing is currently playing.", color=self.brand.error_color), ephemeral=True)
        elif action == "skip":
            p._last_ui_interaction = time.time()
            await interaction.response.defer()
            await p.skip()
        elif action == "stop":
            await interaction.response.defer()
            await p.stop(reason="btn_stop")
        elif action == "like":
            tr = p.current
            if not tr:
                await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Nothing is currently playing.", color=self.brand.error_color), ephemeral=True)
                return
            now_liked, total_u = await db.toggle_like(interaction.user.id, tr.title, tr.artist, tr.webpage_url, tr.duration or 0, tr.thumbnail or "", getattr(tr, "provider", "YouTube"))
            self.like_count = await db.get_url_like_count(tr.webpage_url)
            await self._instant_edit(interaction)
            try:
                await interaction.followup.send(view=LikeReceiptLayout(self.cog, self.ctx, interaction.user.id, tr, now_liked, total_u, color=g_col), ephemeral=True)
            except discord.HTTPException:
                pass
        elif action == "loop":
            p.loop_mode = {"off": "track", "track": "queue", "queue": "off"}.get(p.loop_mode, "off")
            await self._instant_edit(interaction)
        elif action == "shuffle":
            if not p.queue:
                await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO QUEUE", "The upcoming queue is empty.", color=g_col), ephemeral=True)
                return
            p.shuffle_queue()
            await self._instant_edit(interaction)
        elif action == "autoplay":
            p.autoplay = not p.autoplay
            await self._instant_edit(interaction)
        elif action == "queue":
            await interaction.response.send_message(view=StudioQueueLayout(self.cog, p), ephemeral=True)
        elif action == "logs":
            await interaction.response.defer(ephemeral=True)
            layout = StudioLogsLayout(self.brand, interaction.guild, color=g_col)
            await layout.rebuild_async()
            await interaction.followup.send(view=layout, ephemeral=True)
        elif action == "lyrics":
            lcog = self.cog.bot.get_cog("LyricsCog")
            if lcog and hasattr(lcog, "open_lyrics_for_interaction"):
                await lcog.open_lyrics_for_interaction(interaction, p)
            else:
                await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} LYRICS", "Lyrics module is loading—use `/lyrics`.", color=g_col), ephemeral=True)
        elif action == "dsp" and value:
            await p.set_dsp(value)
            await self._instant_edit(interaction)


class QueueFinishedLayout(QueueFinishedCard):
    """End-of-session card wrapping cv2_audio_deck.QueueFinishedCard."""

    def __init__(self, cog, player: MusicPlayer, ctx):
        self.cog, self.player, self.ctx, self._disabled = cog, player, ctx, False
        last = player.history[-1] if player.history else None
        super().__init__(
            theme=_to_deck_theme(cog.brand, player),
            on_action=self._dispatch_action,
            last_title=(last.title if last else ""),
            last_artist=(last.artist if last else ""),
            last_url=(last.webpage_url if last else ""),
            last_duration=(float(last.duration or 0) if last else 0.0),
            guild_hex=getattr(player, "guild_accent_hex", ""),
            assets_dir=_ASSETS_DIR,
            disabled=False,
        )
        self._compact_mobile_buttons()

    @property
    def brand(self):
        return self.cog.brand

    def _compact_mobile_buttons(self):
        """Keep Auto/Replay/Logs/Leave on one mobile row by making Logs & Leave icon-only when emojis exist."""
        for item in self.children:
            for sub in (getattr(item, "children", None) or []):
                if isinstance(sub, ui.ActionRow):
                    btns = [c for c in sub.children if isinstance(c, ui.Button)]
                    if len(btns) >= 4:
                        for btn in btns:
                            lbl = (btn.label or "").strip().lower()
                            if lbl in ("logs", "leave", "disconnect", "exit") and btn.emoji is not None:
                                btn.label = None

    def rebuild(self):
        last = self.player.history[-1] if self.player.history else None
        tmp = QueueFinishedCard(
            theme=_to_deck_theme(self.brand, self.player),
            on_action=self._dispatch_action,
            last_title=(last.title if last else ""),
            last_artist=(last.artist if last else ""),
            last_url=(last.webpage_url if last else ""),
            last_duration=(float(last.duration or 0) if last else 0.0),
            guild_hex=getattr(self.player, "guild_accent_hex", ""),
            assets_dir=_ASSETS_DIR,
            disabled=self._disabled,
        )
        self.clear_items()
        for ch in tmp.children:
            self.add_item(ch)
        self._compact_mobile_buttons()

    async def _ensure_voice(self, interaction: discord.Interaction) -> bool:
        vc = self.player._get_voice_client()
        if vc is not None and vc.is_connected():
            return True
        if interaction.user and getattr(interaction.user, "voice", None) and interaction.user.voice.channel:
            try:
                await self.player.connect(interaction.user.voice.channel)
                return True
            except Exception:
                return False
        return False

    async def _dispatch_action(self, interaction: discord.Interaction, action: str, _val):
        g_col = getattr(self.player, "guild_accent_color", None) or self.brand.color
        if action == "logs":
            await interaction.response.defer(ephemeral=True)
            layout = StudioLogsLayout(self.brand, interaction.guild, color=g_col)
            await layout.rebuild_async()
            await interaction.followup.send(view=layout, ephemeral=True)
            return
        if action == "disconnect":
            self._disabled = True
            self.rebuild()
            await interaction.response.edit_message(view=self)
            await self.player.stop(reason="btn_leave")
            return
        if action == "autoplay":
            self._disabled = True
            self.rebuild()
            await interaction.response.edit_message(view=self)
            if not await self._ensure_voice(interaction):
                return await interaction.followup.send(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Join a voice channel first!", color=self.brand.error_color), ephemeral=True)
            self.player.autoplay = True
            self.player._cancel_idle_task()
            if self.player.history and self.player.current is None:
                self.player.current = self.player.history.pop()
            self.player._swap_banner_next = True
            await self.player.play_next()
            await self.cog._update_controller(self.ctx, self.player)
            return
        if action == "replay":
            if not self.player.history:
                return await interaction.response.send_message(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "No playback history available.", color=self.brand.error_color), ephemeral=True)
            self._disabled = True
            self.rebuild()
            await interaction.response.edit_message(view=self)
            if not await self._ensure_voice(interaction):
                return await interaction.followup.send(view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Join a voice channel first!", color=self.brand.error_color), ephemeral=True)
            self.player._cancel_idle_task()
            for t in self.player.history:
                t.stream_url = ""
            self.player.queue = list(self.player.history)
            self.player.history.clear()
            self.player._swap_banner_next = True
            if self.player.current is None:
                await self.player.play_next()
            await self.cog._update_controller(self.ctx, self.player)


class _RemoveQueueModal(ui.Modal, title="Remove Queued Track"):
    number = ui.TextInput(
        label="Queue Track Number",
        placeholder="e.g. 4 (from the Studio Queue list)",
        max_length=4,
    )

    def __init__(self, layout: "StudioQueueLayout"):
        super().__init__()
        self.layout = layout

    async def on_submit(self, interaction: discord.Interaction):
        try:
            num = int(self.number.value.strip())
        except ValueError:
            await interaction.response.send_message(
                view=StudioCardLayout(self.layout.brand, f"{self.layout.brand.symbol} ALERT", "Enter a valid number.", color=self.layout.brand.error_color),
                ephemeral=True,
            )
            return
        p = self.layout.player
        if num < 1 or num > len(p.queue):
            await interaction.response.send_message(
                view=StudioCardLayout(self.layout.brand, f"{self.layout.brand.symbol} ALERT", f"Invalid slot. Queue has **{len(p.queue)}** track(s).", color=self.layout.brand.error_color),
                ephemeral=True,
            )
            return
        p.remove_track(num - 1)
        self.layout.rebuild()
        await interaction.response.edit_message(view=self.layout)
        if p._controller_ctx:
            await self.layout.cog._update_controller(p._controller_ctx, p)


class StudioQueueLayout(ui.LayoutView):
    """Components V2 Interactive Paginated Queue Deck."""

    PER_PAGE = 8

    def __init__(self, cog, player: MusicPlayer):
        super().__init__(timeout=240)
        self.cog = cog
        self.player = player
        self.page = 0
        self.accent_color = getattr(player, 'guild_accent_color', None) or cog.brand.color
        self.rebuild()

    @property
    def brand(self):
        return self.cog.brand

    def _total_pages(self) -> int:
        return max(1, (len(self.player.queue) - 1) // self.PER_PAGE + 1)

    def rebuild(self):
        self.clear_items()
        b = self.brand
        p = self.player
        total_pages = self._total_pages()
        self.page = max(0, min(self.page, total_pages - 1))
        has_q = len(p.queue) > 0
        q_ico = b_ico(b, "queue", "📋")
        eq_ico = getattr(p, "guild_emojis", {}).get("eq_live") or get_guild_themed_icon(self.cog.bot, p.guild_id, "eq_live") or p.get_live_dot()

        sections = []
        if p.current:
            cur = p.current
            sections.append(
                f"**{eq_ico} Now Playing**\n"
                f"[{cur.title[:48]}]({cur.webpage_url}) — `{cur.artist[:24]}`\n"
                f"{p.get_progress_bar()}"
            )

        start = self.page * self.PER_PAGE
        chunk = p.queue[start : start + self.PER_PAGE]
        if not p.queue:
            sections.append("**Upcoming Tracks (0)**\n`No upcoming tracks queued`")
            foot = b.footer
        else:
            total_dur = sum(float(t.duration or 0) for t in p.queue)
            lines = [f"**Upcoming Tracks ({len(p.queue)})**"]
            for i, t in enumerate(chunk, start + 1):
                req = t.requester.display_name if getattr(t, "requester", None) else "Auto"
                url = t.webpage_url or "https://youtube.com"
                ram_tag = " `⚡`" if (t.stream_url and os.path.isfile(t.stream_url)) else ""
                lines.append(
                    f"`#{i}` [{t.title[:34]}]({url}){ram_tag} • `{t.artist[:16]}` • `{t.format_duration()}` *({req[:10]})*"
                )
            sections.append("\n".join(lines))
            foot = f"Page {self.page + 1}/{total_pages} • Total: {MusicPlayer.format_time(total_dur)} • ⚡ = RAM Ready • {b.footer}"

        if chunk:
            jump_opts = [
                discord.SelectOption(
                    label=f"#{i} {t.title[:75]}",
                    value=str(i - 1),
                    description=f"{t.artist[:45]} • {t.format_duration()}",
                    emoji=ui_ico(b, "play", "▶️"),
                )
                for i, t in enumerate(chunk, start + 1)
            ]
            jump_disabled = False
        else:
            jump_opts = [discord.SelectOption(label="Queue is empty", value="__empty__")]
            jump_disabled = True

        children: list = [
            ui.TextDisplay(f"### {q_ico}  {b.symbol} STUDIO PLAYBACK QUEUE"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(("\n\n".join(sections))[:3800]),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.ActionRow(
                _CBButton(
                    self._on_prev,
                    emoji=ui_ico(b, "pg_prev", "◀️"),
                    style=discord.ButtonStyle.secondary,
                    disabled=(self.page == 0),
                ),
                ui.Button(
                    label=f"{self.page + 1} / {total_pages}",
                    style=discord.ButtonStyle.secondary,
                    disabled=True,
                ),
                _CBButton(
                    self._on_next,
                    emoji=ui_ico(b, "pg_next", "▶️"),
                    style=discord.ButtonStyle.secondary,
                    disabled=(self.page >= total_pages - 1),
                ),
                _CBButton(
                    self._on_shuffle,
                    emoji=ui_ico(b, "shuffle", "🔀"),
                    style=discord.ButtonStyle.secondary,
                    disabled=(not has_q),
                ),
            ),
            ui.ActionRow(
                _CBButton(
                    self._on_remove_modal,
                    emoji=ui_ico(b, "trash", "🗑️"),
                    label="Remove #",
                    style=discord.ButtonStyle.secondary,
                    disabled=(not has_q),
                ),
                _CBButton(
                    self._on_clear,
                    emoji=ui_ico(b, "trash", "🧹"),
                    label="Clear All",
                    style=discord.ButtonStyle.danger,
                    disabled=(not has_q),
                ),
            ),
            ui.ActionRow(
                _CBSelect(
                    self._on_jump,
                    placeholder="Jump To / Play Now from this page...",
                    min_values=1,
                    max_values=1,
                    options=jump_opts,
                    disabled=jump_disabled,
                )
            ),
            ui.TextDisplay(f"-# {foot}"),
        ]
        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

    async def _on_prev(self, interaction: discord.Interaction, _btn):
        if self.page > 0:
            self.page -= 1
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction, _btn):
        self.page += 1
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _on_shuffle(self, interaction: discord.Interaction, _btn):
        self.player.shuffle_queue()
        self.rebuild()
        await interaction.response.edit_message(view=self)
        if self.player._controller_ctx:
            await self.cog._update_controller(self.player._controller_ctx, self.player)

    async def _on_remove_modal(self, interaction: discord.Interaction, _btn):
        await interaction.response.send_modal(_RemoveQueueModal(self))

    async def _on_clear(self, interaction: discord.Interaction, _btn):
        gid = interaction.guild.id if interaction.guild else self.player.guild_id
        ok, reason = await check_control_access(gid, interaction.user, self.player)
        if not ok:
            return await interaction.response.send_message(view=StudioCardLayout(self.brand, f'{self.brand.symbol} ACCESS DENIED', reason, color=self.brand.error_color), ephemeral=True)
        await self.player.clear()
        self.rebuild()
        await interaction.response.edit_message(view=self)
        if self.player._controller_ctx:
            await self.cog._update_controller(self.player._controller_ctx, self.player)

    async def _on_jump(self, interaction: discord.Interaction, select: ui.Select):
        val = select.values[0]
        if val == "__empty__":
            await interaction.response.defer()
            return
        idx = int(val)
        if 0 <= idx < len(self.player.queue):
            await interaction.response.defer()
            chosen = self.player.queue.pop(idx)
            await self.player.play_now(chosen)
            self.rebuild()
            try:
                await interaction.edit_original_response(view=self)
            except discord.HTTPException:
                pass
            if self.player._controller_ctx:
                await self.cog._update_controller(self.player._controller_ctx, self.player)
        else:
            await interaction.response.defer()


class StudioLogsLayout(ui.LayoutView):
    """Components V2 100% Async 3-Tab User Analytics & Play Logs Container."""

    USERS_PER_PAGE = 3

    def __init__(self, brand, guild: discord.Guild, target_user: discord.Member | None = None, color: discord.Color | None = None):
        super().__init__(timeout=240)
        self.brand = brand
        self.guild = guild
        self.target_user = target_user
        self.mode = "users"
        self.page = 0
        self.accent_color = color or brand.color

    @staticmethod
    def _total_pages(total_items: int, per_page: int) -> int:
        return max(1, (total_items - 1) // per_page + 1)

    async def rebuild_async(self):
        self.clear_items()
        b = self.brand
        u_ico = b_ico(b, "user", "👤")
        f_ico = b_ico(b, "fire", "✦")
        c_ico = b_ico(b, "clock", "🕒")
        l_ico = b_ico(b, "logs", "📊")

        prev_dis = True
        next_dis = True

        if self.mode == "users":
            target_id = self.target_user.id if self.target_user else None
            users_data = await db.get_user_grouped_logs(self.guild.id, target_id)
            total_pages = self._total_pages(len(users_data), self.USERS_PER_PAGE)
            self.page = max(0, min(self.page, total_pages - 1))
            prev_dis = self.page == 0
            next_dis = self.page >= total_pages - 1

            heading = (
                f"{u_ico}  {b.symbol} STUDIO LOGS • {self.target_user.display_name.upper()}"
                if self.target_user
                else f"{l_ico}  {b.symbol} LISTENING LOGS • BY USER"
            )
            if not users_data:
                body = "No tracks have been logged in this server yet.\n-# Start playing with `/play` to track per-user plays."
            else:
                blocks = []
                start = self.page * self.USERS_PER_PAGE
                for u in users_data[start : start + self.USERS_PER_PAGE]:
                    mins = int(u["total_dur"] // 60)
                    pw = "play" if u["total_plays"] == 1 else "plays"
                    lines = [
                        f"{u_ico} **{u['user_name']}**  •  `{u['total_plays']} {pw}`  •  `{mins}m`"
                    ]
                    for idx, (title, artist, url, cnt, _last_ts) in enumerate(u["songs"], 1):
                        tl = f"{cnt} time" if cnt == 1 else f"{cnt} times"
                        link = f"[{title[:34]}]({url})" if url else f"**{title[:34]}**"
                        lines.append(f"`#{idx}` {link} — *{artist[:18]}* • **`{tl}`**")
                    blocks.append("\n".join(lines))
                body = ("\n\n".join(blocks))[:3800]
            foot = f"Page {self.page + 1}/{total_pages} • {b.footer}"

        elif self.mode == "top":
            rows = await db.get_top_tracks(self.guild.id, limit=10)
            heading = f"{f_ico}  {b.symbol} MOST PLAYED SERVER TRACKS"
            if not rows:
                body = "No tracks logged yet."
            else:
                lines = []
                for idx, (title, artist, url, cnt, last_dj) in enumerate(rows, 1):
                    tl = f"{cnt} time" if cnt == 1 else f"{cnt} times"
                    link = f"[{title[:38]}]({url})" if url else f"**{title[:38]}**"
                    lines.append(
                        f"`#{idx:02d}` {link} — **{artist[:22]}**\n"
                        f"-# Played **`{tl}`** • Last queued by `{last_dj}`"
                    )
                body = ("\n".join(lines))[:3800]
            foot = f"Top 10 Leaderboard • {b.footer}"

        else:
            rows = await db.get_recent_plays(self.guild.id, limit=10)
            heading = f"{c_ico}  {b.symbol} RECENT STUDIO ACTIVITY"
            if not rows:
                body = "No recent plays recorded."
            else:
                lines = []
                for uname, title, artist, url, played_at in rows:
                    link = f"[{title[:36]}]({url})" if url else f"**{title[:36]}**"
                    lines.append(
                        f"• {link} — `{artist[:20]}`\n"
                        f"-# Queued by **{uname}** • <t:{played_at}:R>"
                    )
                body = ("\n".join(lines))[:3800]
            foot = f"Last 10 Plays • {b.footer}"

        children: list = [
            ui.TextDisplay(f"### {heading}"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(body),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.ActionRow(
                _CBButton(
                    self._on_tab_users,
                    emoji=ui_ico(b, "user", "👥"),
                    label="By User",
                    style=discord.ButtonStyle.primary if self.mode == "users" else discord.ButtonStyle.secondary,
                ),
                _CBButton(
                    self._on_tab_top,
                    emoji=ui_ico(b, "fire", "🔥"),
                    label="Top Tracks",
                    style=discord.ButtonStyle.primary if self.mode == "top" else discord.ButtonStyle.secondary,
                ),
                _CBButton(
                    self._on_tab_recent,
                    emoji=ui_ico(b, "clock", "🕒"),
                    label="Recent",
                    style=discord.ButtonStyle.primary if self.mode == "recent" else discord.ButtonStyle.secondary,
                ),
            ),
            ui.ActionRow(
                _CBButton(
                    self._on_prev,
                    emoji=ui_ico(b, "pg_prev", "◀️"),
                    label="Prev",
                    style=discord.ButtonStyle.secondary,
                    disabled=prev_dis,
                ),
                _CBButton(
                    self._on_next,
                    emoji=ui_ico(b, "pg_next", "▶️"),
                    label="Next",
                    style=discord.ButtonStyle.secondary,
                    disabled=next_dis,
                ),
            ),
            ui.TextDisplay(f"-# {foot}"),
        ]
        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

    async def _on_tab_users(self, interaction: discord.Interaction, _btn):
        self.mode = "users"
        self.page = 0
        await self.rebuild_async()
        await interaction.response.edit_message(view=self)

    async def _on_tab_top(self, interaction: discord.Interaction, _btn):
        self.mode = "top"
        self.page = 0
        await self.rebuild_async()
        await interaction.response.edit_message(view=self)

    async def _on_tab_recent(self, interaction: discord.Interaction, _btn):
        self.mode = "recent"
        self.page = 0
        await self.rebuild_async()
        await interaction.response.edit_message(view=self)

    async def _on_prev(self, interaction: discord.Interaction, _btn):
        if self.page > 0:
            self.page -= 1
        await self.rebuild_async()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction, _btn):
        self.page += 1
        await self.rebuild_async()
        await interaction.response.edit_message(view=self)


class _RemoveLikedModal(ui.Modal, title="Remove Liked Track"):
    number = ui.TextInput(
        label="Track Number",
        placeholder="e.g. 2 (from your /viewliked vault)",
        max_length=4,
    )

    def __init__(self, layout: "LikedSongLayout"):
        super().__init__()
        self.layout = layout

    async def on_submit(self, interaction: discord.Interaction):
        try:
            num = int(self.number.value.strip())
        except ValueError:
            await interaction.response.send_message(
                view=StudioCardLayout(self.layout.brand, f"{self.layout.brand.symbol} ALERT", "Please enter a valid number.", color=self.layout.brand.error_color),
                ephemeral=True,
            )
            return
        if num < 1 or num > len(self.layout.tracks):
            await interaction.response.send_message(
                view=StudioCardLayout(self.layout.brand, f"{self.layout.brand.symbol} ALERT", f"Invalid number. You have **{len(self.layout.tracks)}** liked song(s).", color=self.layout.brand.error_color),
                ephemeral=True,
            )
            return
        url_to_remove = self.layout.tracks[num - 1][0]
        await db.remove_liked(self.layout.user_id, url_to_remove)
        self.layout.tracks.pop(num - 1)
        self.layout.rebuild()
        await interaction.response.edit_message(view=self.layout)


class LikedSongLayout(ui.LayoutView):
    """Components V2 Paginated Liked Songs Vault for /viewliked."""

    PER_PAGE = 6

    def __init__(self, cog, ctx, user_id: int, tracks: list, page: int = 0, color: discord.Color | None = None):
        super().__init__(timeout=300)
        self.cog = cog
        self.ctx = ctx
        self.user_id = user_id
        self.tracks = list(tracks)
        self.accent_color = color or cog.brand.color
        self.page = page
        self.rebuild()

    @property
    def brand(self):
        return self.cog.brand

    def _total_pages(self) -> int:
        return max(1, (len(self.tracks) - 1) // self.PER_PAGE + 1)

    def rebuild(self):
        self.clear_items()
        b = self.brand
        h_ico = b_ico(b, "like_on", "❤️")

        if not self.tracks:
            self.add_item(
                ui.Container(
                    ui.TextDisplay(f"### {h_ico}  {b.symbol} STUDIO VAULT • EMPTY"),
                    ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
                    ui.TextDisplay("Your Liked Songs Vault is empty. Click the heart on the player or use `/like` to save tracks."),
                    ui.TextDisplay(f"-# {b.footer}"),
                    accent_colour=getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color,
                )
            )
            return

        total_pages = self._total_pages()
        self.page = max(0, min(self.page, total_pages - 1))
        start = self.page * self.PER_PAGE
        chunk = self.tracks[start : start + self.PER_PAGE]
        total_dur = sum(float(t[3] or 0) for t in self.tracks)

        lines = [
            f"-# Saved Collection: **`{len(self.tracks)} track(s)`** • Total Duration: **`{MusicPlayer.format_time(total_dur)}`**\n"
        ]
        for i, (url, title, artist, duration, _thumb, _prov) in enumerate(chunk, start + 1):
            dur_str = MusicPlayer.format_time(duration) if duration else "Live"
            lines.append(f"`#{i}` [{title[:44]}]({url}) • `{artist or 'Unknown'}` • `{dur_str}`")

        children: list = [
            ui.TextDisplay(f"### {h_ico}  {b.symbol} STUDIO VAULT • LIKED SONGS ({self.page + 1}/{total_pages})"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay("\n".join(lines)),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.ActionRow(
                _CBButton(
                    self._on_prev,
                    emoji=ui_ico(b, "pg_prev", "◀️"),
                    style=discord.ButtonStyle.secondary,
                    disabled=(self.page == 0),
                ),
                _CBButton(
                    self._on_next,
                    emoji=ui_ico(b, "pg_next", "▶️"),
                    style=discord.ButtonStyle.secondary,
                    disabled=(self.page >= total_pages - 1),
                ),
                _CBButton(
                    self._on_remove,
                    emoji=ui_ico(b, "trash", "🗑️"),
                    label="Remove #",
                    style=discord.ButtonStyle.danger,
                ),
                _CBButton(
                    self._on_play_all,
                    emoji=ui_ico(b, "play", "▶️"),
                    label="Queue All",
                    style=discord.ButtonStyle.success,
                ),
            ),
            ui.TextDisplay(f"-# {b.footer}"),
        ]
        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

    async def _on_prev(self, interaction: discord.Interaction, _btn):
        if self.page > 0:
            self.page -= 1
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _on_next(self, interaction: discord.Interaction, _btn):
        self.page += 1
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _on_remove(self, interaction: discord.Interaction, _btn):
        await interaction.response.send_modal(_RemoveLikedModal(self))

    async def _on_play_all(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        gid = interaction.guild.id if interaction.guild else self.ctx.guild.id
        player = get_player(self.cog.bot, gid)
        user_voice = getattr(interaction.user, "voice", None)
        if not user_voice or not user_voice.channel:
            await interaction.followup.send(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} ALERT", "Join a voice channel first!", color=self.brand.error_color),
                ephemeral=True,
            )
            return
        try:
            await player.connect(user_voice.channel)
        except (discord.Forbidden, discord.HTTPException, TimeoutError, discord.ClientException):
            await interaction.followup.send(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} ALERT", "Voice connection timed out or denied — please retry.", color=self.brand.error_color),
                ephemeral=True,
            )
            return

        added = 0
        for url, title, artist, duration, thumb, prov in self.tracks:
            player.queue.append(
                Track(
                    title=title or "Unknown Title",
                    artist=artist or "Unknown Artist",
                    duration=float(duration or 0),
                    stream_url="",
                    webpage_url=("" if is_suspicious_artist_or_title(artist or "", title or "") else url),
                    source_url=url,
                    requester=interaction.user,
                    provider=prov or "Liked Songs",
                    thumbnail=thumb or "",
                )
            )
            added += 1

        if added > 0:
            if self.ctx:
                player._controller_ctx = self.ctx
            if not player.is_actively_running():
                player.current = None
                await player.play_next()
            if player._controller_ctx:
                await self.cog._update_controller(player._controller_ctx, player)
            await interaction.followup.send(
                view=StudioCardLayout(
                    self.brand,
                    f"{b_ico(self.brand, 'like_on', '❤️')}  {self.brand.symbol} VAULT QUEUED",
                    f"Loaded **{added}** liked song(s) into the active studio session.",
                    color=self.accent_color,
                ),
                ephemeral=True,
            )
