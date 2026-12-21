"""
Components V2 Studio OS UI Library (utils/player_ui.py) — discord.py 2.7.1

Provides unified Components V2 Containers (LayoutView) with 28 custom monochrome
studio icons and zero legacy embeds across the entire bot:
  - StudioCardLayout    (Command receipts, alerts, /volume, /dsp, /seek, /grab DM)
  - TrackAddedLayout    (Components V2 ephemeral 'Added to Queue' card)
  - LikeReceiptLayout   (Private per-user Like Vault confirmation + 'Open My Vault')
  - StudioPlayerLayout  (4-row zero-orphan hardware deck + live per-track like counter)
  - QueueFinishedLayout (Components V2 end-of-session card)
  - StudioQueueLayout   (Components V2 interactive paginated queue + Jump-To dropdown)
  - StudioLogsLayout    (Components V2 3-tab async user analytics dashboard)
  - LikedSongLayout     (Components V2 paginated Liked Songs Vault)
"""

import os
import time
import discord
from discord import ui

from utils.config import get_guild_color, get_guild_themed_icon
from utils.database import db
from utils.permissions import check_control_access
from utils.audio_source import Track, DSP_PRESETS, get_dsp_info, is_suspicious_artist_or_title
from utils.player import MusicPlayer
from utils.lavalink_player import get_backend_player as get_player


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


def resolve_banner_media(brand, player, is_paused: bool) -> tuple[str, str]:
    """Return (media_url_or_attachment_uri, local_file_path_if_zero_cdn)."""
    ext_url = getattr(brand, "paused_banner_url", "") if is_paused else getattr(brand, "banner_url", "")
    if ext_url:
        return ext_url, ""
    base_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets")
    hx = getattr(player, "guild_accent_hex", "") if player else ""
    if hx:
        g_name = f"paused-{hx}.png" if is_paused else f"eq-{hx}.gif"
        g_path = os.path.join(base_dir, "guilds", g_name)
        if not os.path.isfile(g_path) and is_paused:
            try:
                from scripts.generate_assets import generate_color_pack
                generate_color_pack(hx, os.path.join(base_dir, "guilds"))
            except Exception:
                pass
        if os.path.isfile(g_path):
            return f"attachment://{g_name}", g_path
    theme = getattr(brand, "asset_theme", "sounddeck")
    fname = f"paused-{theme}.png" if is_paused else f"eq-{theme}.gif"
    fpath = os.path.join(base_dir, fname)
    if os.path.isfile(fpath):
        return f"attachment://{fname}", fpath
    return "", ""


def build_banner_file(brand, player, is_paused: bool) -> discord.File | None:
    uri, lpath = resolve_banner_media(brand, player, is_paused)
    if lpath and uri.startswith("attachment://"):
        return discord.File(lpath, filename=os.path.basename(lpath))
    return None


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


class StudioCardLayout(ui.LayoutView):
    """Unified Components V2 Container for any command card, receipt, or DM."""

    def __init__(
        self,
        brand,
        title: str,
        body: str,
        *,
        color: discord.Color | None = None,
        thumbnail: str = "",
        banner: str = "",
        footer: str | None = None,
        link_buttons: list[tuple[str, str]] | None = None,
    ):
        super().__init__(timeout=None)
        accent = color if color is not None else brand.color
        foot = footer if footer is not None else brand.footer

        children: list = [
            ui.TextDisplay(f"### {title}"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
        ]

        if thumbnail:
            children.append(
                ui.Section(
                    ui.TextDisplay(body),
                    accessory=ui.Thumbnail(media=thumbnail),
                )
            )
        else:
            children.append(ui.TextDisplay(body))

        if banner:
            children.append(ui.MediaGallery(discord.MediaGalleryItem(media=banner)))

        if link_buttons:
            btns = [
                ui.Button(label=lbl, url=url, style=discord.ButtonStyle.link)
                for lbl, url in link_buttons[:5]
            ]
            children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
            children.append(ui.ActionRow(*btns))

        if foot:
            children.append(ui.TextDisplay(f"-# {foot}"))

        self.add_item(ui.Container(*children, accent_colour=accent))


class TrackAddedLayout(ui.LayoutView):
    """Components V2 ephemeral 'Added to Queue' card with Play Now & Remove inside."""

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
        b = self.brand
        t = self.track
        q_ico = b_ico(b, "queue", "📋")
        clk = b_ico(b, "clock", "⏱️")
        usr = b_ico(b, "user", "👤")

        body = (
            f"**[{t.title}]({t.webpage_url})**\n"
            f"by **{t.artist}**\n\n"
            f"-# {q_ico} Slot: `#{self.pos}`  •  {clk} `{t.format_duration()}`  •  {usr} {self.requester.mention}"
        )
        children: list = [
            ui.TextDisplay(f"### {q_ico}  {b.symbol} STUDIO QUEUE • TRACK ADDED"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
        ]
        if t.thumbnail:
            children.append(
                ui.Section(ui.TextDisplay(body), accessory=ui.Thumbnail(media=t.thumbnail))
            )
        else:
            children.append(ui.TextDisplay(body))

        children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
        children.append(
            ui.ActionRow(
                _CBButton(
                    self._on_play_now,
                    emoji=ui_ico(b, "play", "▶️"),
                    label="Play Now",
                    style=discord.ButtonStyle.success,
                ),
                _CBButton(
                    self._on_remove,
                    emoji=ui_ico(b, "trash", "🗑️"),
                    label="Remove",
                    style=discord.ButtonStyle.danger,
                ),
            )
        )
        children.append(ui.TextDisplay(f"-# {b.footer}"))
        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

    async def _on_play_now(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        for i, t in enumerate(self.player.queue):
            if t.webpage_url == self.track.webpage_url:
                self.player.queue.pop(i)
                break
        await self.player.play_now(self.track)
        b = self.brand
        done = StudioCardLayout(
            b,
            f"{b_ico(b, 'play', '▶️')}  {b.symbol} BUMPED TO NOW PLAYING",
            f"**[{self.track.title}]({self.track.webpage_url})**\nby **{self.track.artist}** • `{self.track.format_duration()}`",
            thumbnail=self.track.thumbnail or "",
            color=getattr(self, "accent_color", b.color),
        )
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
        t_ico = b_ico(b, "trash", "🗑️")
        done = StudioCardLayout(
            b,
            f"{t_ico}  {b.symbol} STUDIO QUEUE",
            (
                f"Removed **[{self.track.title}]({url})** from the upcoming queue."
                if removed
                else f"**{self.track.title}** is no longer in the queue."
            ),
            color=getattr(self, "accent_color", b.color),
        )
        try:
            await interaction.edit_original_response(view=done)
        except discord.HTTPException:
            pass
        if self.player._controller_ctx:
            await self.cog._update_controller(self.player._controller_ctx, self.player)


class LikeReceiptLayout(ui.LayoutView):
    """Private per-user confirmation card sent ephemerally when clicking the heart."""

    def __init__(self, cog, ctx, user_id: int, track: Track, now_liked: bool, total_likes: int, color: discord.Color | None = None):
        super().__init__(timeout=180)
        self.cog = cog
        self.ctx = ctx
        self.user_id = user_id
        self.accent_color = color or cog.brand.color
        b = cog.brand
        ico = b_ico(b, "like_on", "❤️") if now_liked else b_ico(b, "like_off", "🤍")
        status_title = (
            f"{ico}  {b.symbol} SAVED TO YOUR VAULT"
            if now_liked
            else f"{ico}  {b.symbol} REMOVED FROM YOUR VAULT"
        )
        action_word = "Added" if now_liked else "Removed"
        body = (
            f"**[{track.title}]({track.webpage_url})**\n"
            f"by **{track.artist}**\n\n"
            f"-# {action_word} in **your personal** Liked Songs • Vault Total: `{total_likes} track(s)`"
        )
        children: list = [
            ui.TextDisplay(f"### {status_title}"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
        ]
        if track.thumbnail:
            children.append(
                ui.Section(ui.TextDisplay(body), accessory=ui.Thumbnail(media=track.thumbnail))
            )
        else:
            children.append(ui.TextDisplay(body))
        children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
        children.append(
            ui.ActionRow(
                _CBButton(
                    self._on_open_vault,
                    emoji=ui_ico(b, "like_on", "❤️"),
                    label="Open My Vault",
                    style=discord.ButtonStyle.secondary,
                )
            )
        )
        children.append(ui.TextDisplay(f"-# Only visible to you • {b.footer}"))
        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

    async def _on_open_vault(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        rows = await db.get_liked_songs(interaction.user.id)
        vault = LikedSongLayout(self.cog, self.ctx, interaction.user.id, rows)
        await interaction.followup.send(view=vault, ephemeral=True)


class StudioPlayerLayout(ui.LayoutView):
    """Components V2 4-Row Zero-Orphan Hardware Deck with Live Per-Track Like Counter."""

    def __init__(self, cog, player: MusicPlayer, ctx, is_liked: bool = False, like_count: int = 0):
        super().__init__(timeout=None)
        self.cog = cog
        self.player = player
        self.ctx = ctx
        self.like_count = max(int(like_count or 0), 1 if is_liked else 0)
        self.rebuild()

    @property
    def brand(self):
        return self.cog.brand

    def rebuild(self):
        self.clear_items()
        b = self.brand
        p = self.player
        track = p.current

        if track is None:
            self.add_item(
                ui.Container(
                    ui.TextDisplay(f"### {b.symbol} STUDIO IDLE\nNo track currently playing."),
                    accent_colour=getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color,
                )
            )
            return

        is_paused = p.is_paused
        eq_key = "eq_mono" if getattr(p, "guild_accent_color", None) is not None else "eq_live"
        eq_emoji = getattr(p, "guild_emojis", {}).get("eq_live") or get_guild_themed_icon(self.cog.bot, p.guild_id, "eq_live") or b_ico(b, eq_key, "")
        eq_bars = p.get_animated_eq()
        dot = p.get_live_dot()

        if is_paused:
            header_md = f"### ◌  {b.symbol} PAUSED  •  STUDIO HOLD"
        else:
            lead_icon = f"{eq_emoji} " if eq_emoji else f"{dot} "
            header_md = f"### {lead_icon}{b.symbol} NOW PLAYING  •  `{eq_bars}`"

        vol_pct = int(round(p.volume * 100))
        vol_ico = b_ico(b, "mute", "🔇") if vol_pct == 0 else b_ico(b, "vol", "🔊")
        q_ico = b_ico(b, "queue", "📋")
        dsp_ico = b_ico(b, "dsp", "🎛️")
        usr_ico = b_ico(b, "user", "👤")
        dsp_name, dsp_spec, _, _ = get_dsp_info(p.dsp_mode)

        req_mention = (
            track.requester.mention
            if getattr(track, "requester", None)
            else (self.ctx.author.mention if self.ctx else "`Autoplay`")
        )

        thumb_url = track.thumbnail or (
            self.ctx.me.display_avatar.url if (self.ctx and self.ctx.me) else ""
        )
        title_block = (
            f"## [{track.title}]({track.webpage_url})\n"
            f"by **{track.artist}**"
        )
        meta_block = (
            f"{p.get_progress_bar()}\n"
            f"-# {vol_ico} `{vol_pct}%`  •  {q_ico} `{len(p.queue)}`  •  {dsp_ico} `{dsp_name}`\n"
            f"-# {usr_ico} {req_mention}"
        )

        children: list = [
            ui.TextDisplay(header_md),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
        ]

        if thumb_url:
            children.append(
                ui.Section(
                    ui.TextDisplay(title_block),
                    ui.TextDisplay(meta_block),
                    accessory=ui.Thumbnail(media=thumb_url),
                )
            )
        else:
            children.append(ui.TextDisplay(f"{title_block}\n\n{meta_block}"))

        banner_url, _ = resolve_banner_media(b, p, is_paused)
        if banner_url:
            children.append(ui.MediaGallery(discord.MediaGalleryItem(media=banner_url)))

        if p.queue:
            nxt = p.queue[0]
            ram_tag = (
                " • `⚡ RAM`"
                if (nxt.stream_url and os.path.isfile(nxt.stream_url))
                else ""
            )
            up_next_md = (
                f"-# **❯ Up Next:** [{nxt.title[:40]}]({nxt.webpage_url}) • "
                f"`{nxt.artist[:18]}` • `{nxt.format_duration()}`{ram_tag}"
            )
        else:
            up_next_md = (
                "-# **❯ Up Next:** `Autoplay • Smart Pick`"
                if p.autoplay
                else "-# **❯ Up Next:** `No tracks queued`"
            )

        lk_key, lk_fb = ("like_on", "❤️") if self.like_count > 0 else ("like_off", "🤍")
        lk_label = str(self.like_count) if self.like_count > 0 else None
        children.append(
            ui.Section(
                ui.TextDisplay(up_next_md),
                accessory=_CBButton(
                    self._on_like,
                    emoji=ui_ico(b, lk_key, lk_fb),
                    label=lk_label,
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_like",
                ),
            )
        )
        children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))

        # Row 0: 4 Uniform Icon-Only Transports
        pp_key, pp_fb = ("play", "▶️") if is_paused else ("pause", "⏸️")
        children.append(
            ui.ActionRow(
                _CBButton(
                    self._on_prev,
                    emoji=ui_ico(b, "prev", "⏮️"),
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_prev",
                ),
                _CBButton(
                    self._on_pause,
                    emoji=ui_ico(b, pp_key, pp_fb),
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_pp",
                ),
                _CBButton(
                    self._on_skip,
                    emoji=ui_ico(b, "skip", "⏭️"),
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_skip",
                ),
                _CBButton(
                    self._on_stop,
                    emoji=ui_ico(b, "stop", "⏹️"),
                    style=discord.ButtonStyle.danger,
                    custom_id="cv2_stop",
                ),
            )
        )

        # Row 1: Loop (Loop / Track / Queue) + Shuffle + Auto
        loop_labels = {"off": "Loop", "track": "Track", "queue": "Queue"}
        loop_styles = {
            "off": discord.ButtonStyle.secondary,
            "track": discord.ButtonStyle.primary,
            "queue": discord.ButtonStyle.success,
        }
        children.append(
            ui.ActionRow(
                _CBButton(
                    self._on_loop,
                    emoji=ui_ico(b, "loop", "🔁"),
                    label=loop_labels.get(p.loop_mode, "Loop"),
                    style=loop_styles.get(p.loop_mode, discord.ButtonStyle.secondary),
                    custom_id="cv2_loop",
                ),
                _CBButton(
                    self._on_shuffle,
                    emoji=ui_ico(b, "shuffle", "🔀"),
                    label=None,
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_shuffle",
                ),
                _CBButton(
                    self._on_autoplay,
                    emoji=ui_ico(b, "autoplay", "🔄"),
                    label="Auto",
                    style=discord.ButtonStyle.success if p.autoplay else discord.ButtonStyle.secondary,
                    custom_id="cv2_autoplay",
                ),
            )
        )

        # Row 2: Queue + Logs + Lyrics
        children.append(
            ui.ActionRow(
                _CBButton(
                    self._on_queue,
                    emoji=ui_ico(b, "queue", "📜"),
                    label="Queue",
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_queue",
                ),
                _CBButton(
                    self._on_logs,
                    emoji=ui_ico(b, "logs", "📊"),
                    label="Logs",
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_logs",
                ),
                _CBButton(
                    self._on_lyrics,
                    emoji=ui_ico(b, "lyrics", "🎤"),
                    label=None,
                    style=discord.ButtonStyle.secondary,
                    custom_id="cv2_lyrics",
                ),
            )
        )

        # Row 3: Live Studio Mastering DSP Dropdown
        dsp_ui_ico = ui_ico(b, "dsp", "🎛️")
        dsp_opts = [
            discord.SelectOption(
                label=f"DSP: {name}",
                value=key,
                description=spec,
                emoji=dsp_ui_ico,
                default=(key == p.dsp_mode),
            )
            for key, (name, spec, _spd, _af) in DSP_PRESETS.items()
        ]
        children.append(
            ui.ActionRow(
                _CBSelect(
                    self._on_dsp,
                    placeholder="Studio Mastering DSP Rack...",
                    min_values=1,
                    max_values=1,
                    options=dsp_opts,
                    custom_id="cv2_dsp",
                )
            )
        )

        pipe_tag = "`48kHz Opus`" if p.dsp_mode == "studio" else f"`48kHz` • `{dsp_name}`"
        children.append(ui.TextDisplay(f"-# {b.footer}  •  {pipe_tag}"))

        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

    async def _guard(self, interaction: discord.Interaction) -> bool:
        gid = interaction.guild.id if interaction.guild else self.player.guild_id
        ok, reason = await check_control_access(gid, interaction.user, self.player)
        if not ok:
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} ACCESS DENIED", reason, color=self.brand.error_color),
                ephemeral=True,
            )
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

    async def _on_prev(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        p = self.player
        p._last_ui_interaction = time.time()
        if len(p.history) >= 1:
            await interaction.response.defer()
            prev_track = p.history.pop()
            if p.current:
                p.queue.insert(0, p.current)
            p.queue.insert(0, prev_track)
            p.current = None
            p._skipping = True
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
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "No previous track in history.", color=self.brand.error_color),
                ephemeral=True,
            )

    async def _on_pause(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        p = self.player
        if p.is_paused:
            await p.resume()
            await self._instant_edit(interaction, swap_banner=True)
        elif p.is_playing():
            await p.pause()
            await self._instant_edit(interaction, swap_banner=True)
        else:
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Nothing is currently playing.", color=self.brand.error_color),
                ephemeral=True,
            )

    async def _on_skip(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        self.player._last_ui_interaction = time.time()
        await interaction.response.defer()
        await self.player.skip()

    async def _on_like(self, interaction: discord.Interaction, _btn):
        track = self.player.current
        if not track:
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Nothing is currently playing.", color=self.brand.error_color),
                ephemeral=True,
            )
            return
        now_liked, total_user_likes = await db.toggle_like(
            interaction.user.id,
            track.title,
            track.artist,
            track.webpage_url,
            track.duration or 0,
            track.thumbnail or "",
            getattr(track, "provider", "YouTube"),
        )
        self.like_count = await db.get_url_like_count(track.webpage_url)
        await self._instant_edit(interaction)
        receipt = LikeReceiptLayout(
            self.cog, self.ctx, interaction.user.id, track, now_liked, total_user_likes,
            color=getattr(self.player, 'guild_accent_color', None) or self.brand.color
        )
        try:
            await interaction.followup.send(view=receipt, ephemeral=True)
        except discord.HTTPException:
            pass

    async def _on_stop(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        await interaction.response.defer()
        await self.player.stop()

    async def _on_loop(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        cycle = {"off": "track", "track": "queue", "queue": "off"}
        self.player.loop_mode = cycle.get(self.player.loop_mode, "off")
        await self._instant_edit(interaction)

    async def _on_shuffle(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        if not self.player.queue:
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO QUEUE", "The upcoming queue is empty.", color=getattr(self.player, "guild_accent_color", None) or self.brand.color),
                ephemeral=True,
            )
            return
        self.player.shuffle_queue()
        await self._instant_edit(interaction)

    async def _on_autoplay(self, interaction: discord.Interaction, _btn):
        if not await self._guard(interaction):
            return
        self.player.autoplay = not self.player.autoplay
        await self._instant_edit(interaction)

    async def _on_queue(self, interaction: discord.Interaction, _btn):
        layout = StudioQueueLayout(self.cog, self.player)
        await interaction.response.send_message(view=layout, ephemeral=True)

    async def _on_logs(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        layout = StudioLogsLayout(self.brand, interaction.guild, color=getattr(self.player, 'guild_accent_color', None) or self.brand.color)
        await layout.rebuild_async()
        await interaction.followup.send(view=layout, ephemeral=True)

    async def _on_lyrics(self, interaction: discord.Interaction, _btn):
        lyrics_cog = self.cog.bot.get_cog("LyricsCog")
        if lyrics_cog and hasattr(lyrics_cog, "open_lyrics_for_interaction"):
            await lyrics_cog.open_lyrics_for_interaction(interaction, self.player)
        else:
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} LYRICS", "Lyrics module is loading—use `/lyrics`.", color=getattr(self.player, "guild_accent_color", None) or self.brand.color),
                ephemeral=True,
            )

    async def _on_dsp(self, interaction: discord.Interaction, select: ui.Select):
        if not await self._guard(interaction):
            return
        mode = select.values[0]
        await self.player.set_dsp(mode)
        await self._instant_edit(interaction)


class QueueFinishedLayout(ui.LayoutView):
    """Components V2 In-Card Queue Finished Container."""

    def __init__(self, cog, player: MusicPlayer, ctx):
        super().__init__(timeout=None)
        self.cog = cog
        self.player = player
        self.ctx = ctx
        self._disabled = False
        self.rebuild()

    @property
    def brand(self):
        return self.cog.brand

    def rebuild(self):
        self.clear_items()
        b = self.brand
        p = self.player

        last_md = ""
        if p.history:
            last = p.history[-1]
            last_md = f"\n-# **Last Played:** [{last.title}]({last.webpage_url}) • `{last.artist}` • `{last.format_duration()}`"

        children: list = [
            ui.TextDisplay(f"### ◌  {b.symbol} STUDIO QUEUE FINISHED"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(f"The playback queue has ended. Choose an action below:{last_md}"),
        ]

        paused_banner, _ = resolve_banner_media(b, p, is_paused=True)
        if paused_banner:
            children.append(ui.MediaGallery(discord.MediaGalleryItem(media=paused_banner)))

        children.append(ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small))
        children.append(
            ui.ActionRow(
                _CBButton(
                    self._on_autoplay,
                    emoji=ui_ico(b, "autoplay", "🔄"),
                    label="Auto",
                    style=discord.ButtonStyle.success,
                    disabled=self._disabled,
                    custom_id="cv2_qf_ap",
                ),
                _CBButton(
                    self._on_replay,
                    emoji=ui_ico(b, "loop", "🔁"),
                    label="Replay",
                    style=discord.ButtonStyle.primary,
                    disabled=self._disabled,
                    custom_id="cv2_qf_rep",
                ),
                _CBButton(
                    self._on_logs,
                    emoji=ui_ico(b, "logs", "📊"),
                    label="Logs",
                    style=discord.ButtonStyle.secondary,
                    disabled=self._disabled,
                    custom_id="cv2_qf_logs",
                ),
                _CBButton(
                    self._on_dc,
                    emoji=ui_ico(b, "stop", "⏹️"),
                    label="Leave",
                    style=discord.ButtonStyle.danger,
                    disabled=self._disabled,
                    custom_id="cv2_qf_dc",
                ),
            )
        )
        children.append(ui.TextDisplay(f"-# {b.footer}"))
        accent = getattr(self, 'accent_color', None) or (getattr(self.player, 'guild_accent_color', None) if hasattr(self, 'player') else None) or b.color
        self.add_item(ui.Container(*children, accent_colour=accent))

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

    async def _on_autoplay(self, interaction: discord.Interaction, _btn):
        self._disabled = True
        self.rebuild()
        await interaction.response.edit_message(view=self)
        if not await self._ensure_voice(interaction):
            await interaction.followup.send(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Join a voice channel first!", color=self.brand.error_color),
                ephemeral=True,
            )
            return
        self.player.autoplay = True
        self.player._cancel_idle_task()
        if self.player.history and self.player.current is None:
            self.player.current = self.player.history.pop()
        self.player._swap_banner_next = True
        await self.player.play_next()
        await self.cog._update_controller(self.ctx, self.player)

    async def _on_replay(self, interaction: discord.Interaction, _btn):
        if not self.player.history:
            await interaction.response.send_message(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "No playback history available.", color=self.brand.error_color),
                ephemeral=True,
            )
            return
        self._disabled = True
        self.rebuild()
        await interaction.response.edit_message(view=self)
        if not await self._ensure_voice(interaction):
            await interaction.followup.send(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} STUDIO ALERT", "Join a voice channel first!", color=self.brand.error_color),
                ephemeral=True,
            )
            return
        self.player._cancel_idle_task()
        for t in self.player.history:
            t.stream_url = ""
        self.player.queue = list(self.player.history)
        self.player.history.clear()
        if self.player.current is None:
            self.player._swap_banner_next = True
        await self.player.play_next()
        await self.cog._update_controller(self.ctx, self.player)

    async def _on_logs(self, interaction: discord.Interaction, _btn):
        await interaction.response.defer(ephemeral=True)
        layout = StudioLogsLayout(self.brand, interaction.guild, color=getattr(self.player, 'guild_accent_color', None) or self.brand.color)
        await layout.rebuild_async()
        await interaction.followup.send(view=layout, ephemeral=True)

    async def _on_dc(self, interaction: discord.Interaction, _btn):
        self._disabled = True
        self.rebuild()
        await interaction.response.edit_message(view=self)
        await self.player.stop()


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
        except (discord.Forbidden, discord.HTTPException):
            await interaction.followup.send(
                view=StudioCardLayout(self.brand, f"{self.brand.symbol} ALERT", "Cannot join your voice channel.", color=self.brand.error_color),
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
