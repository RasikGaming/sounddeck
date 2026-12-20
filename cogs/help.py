"""
Help Cog — Interactive 4-Tab Studio Command Guide (/help, phelp)
"""

import discord
from discord import ui
from discord.ext import commands

from utils.config import get_guild_color
from utils.player_ui import b_ico, ui_ico


class _HelpBtn(ui.Button):
    def __init__(self, cb, **kwargs):
        super().__init__(**kwargs)
        self._cb = cb

    async def callback(self, interaction: discord.Interaction):
        await self._cb(interaction, self)


class StudioHelpLayout(ui.LayoutView):
    """Interactive 4-tab user-friendly command guide."""

    def __init__(self, brand, color: discord.Color | None = None, timeout: int = 180):
        super().__init__(timeout=timeout)
        self.brand = brand
        self.tab = "playback"
        self.accent_color = color or brand.color
        self.rebuild()

    def _get_page(self) -> tuple[str, str]:
        b = self.brand
        p = b.prefix
        play_i = b_ico(b, "play", "▶️")
        q_i = b_ico(b, "queue", "📋")
        dsp_i = b_ico(b, "dsp", "🎛️")
        like_i = b_ico(b, "like_on", "❤️")

        if self.tab == "playback":
            title = f"{play_i}  {b.symbol} {b.name} • PLAYBACK COMMANDS"
            body = (
                f"**`/play <song or link>`** *(`{p}p`, `{p}play`)*\n"
                "-# Play from Spotify, Apple Music, YouTube, JioSaavn, Deezer, Tidal, SoundCloud & more.\n"
                f"**`/join`** *(`{p}j`, `{p}move`)* — Summon the bot or move music to your current VC.\n"
                f"**`/pause`** / **`/resume`** — Pause or resume playback instantly.\n"
                f"**`/skip`** *(`{p}s`)* — Skip to the next song in the queue.\n"
                f"**`/stop`** — Stop music, clear the queue, and leave the voice channel.\n"
                f"**`/seek <time>`** — Jump to a timestamp (e.g. `1:30`, `+15`, `-15`).\n"
                f"**`/forward [sec]`** / **`/rewind [sec]`** — Skip forward or back (default 10s).\n"
                f"**`/player`** *(`{p}deck`)* — Move or refresh the music player in this channel.\n"
                f"**`/np`** *(`{p}now`)* — Privately preview the current song."
            )
            return title, body

        if self.tab == "queue":
            title = f"{q_i}  {b.symbol} {b.name} • QUEUE & MODES"
            body = (
                f"**`/queue`** *(`{p}q`)* — Browse all upcoming songs, jump to any track, or edit slots.\n"
                f"**`/shuffle`** *(`{p}sh`)* — Randomize the upcoming queue.\n"
                f"**`/autoplay`** *(`{p}ap`)* — Keep the vibe going with smart same-genre recommendations.\n"
                f"**`/clear`** — Remove all upcoming songs while keeping the current song playing.\n"
                f"**`/removedupes`** *(`{p}dupes`)* — Remove duplicate tracks from the queue.\n"
                f"**`/leavecleanup`** — Remove queued tracks from members who left the VC."
            )
            return title, body

        if self.tab == "audio":
            title = f"{dsp_i}  {b.symbol} {b.name} • AUDIO FILTERS & LYRICS"
            body = (
                f"**`/dsp [preset]`** *(`{p}eq`, `{p}filter`)*\n"
                "-# Switch live audio presets: `Studio Master`, `Sub-Bass Boost`, `Vocal Clarity`, `Slowed + Reverb`, `Nightcore`, `8D Spatial`, or `Pure Flat`.\n"
                f"**`/volume [0-250]`** *(`{p}vol`)* — Adjust playback volume smoothly without restarting.\n"
                f"**`/lyrics [song]`** *(`{p}lyr`)* — View lyrics with real-time **Live Sync** karaoke mode.\n"
                f"**`/grab`** — Send the current song & Spotify link to your DMs.\n"
                f"**`/sleep <min>`** — Fade out and disconnect after a timer."
            )
            return title, body

        title = f"{like_i}  {b.symbol} {b.name} • LIKED VAULT & STATS"
        body = (
            f"**`/like`** — Save or remove the current song in your personal Liked Songs.\n"
            f"**`/viewliked`** *(`{p}vl`)* — Browse, remove, or queue all of your saved songs.\n"
            f"**`/playliked`** *(`{p}pl`)* — Play a random track from your Liked Songs.\n"
            f"**`/removelike <#>`** / **`/clearliked`** — Remove a specific song or clear your vault.\n"
            f"**`/logs [user]`** *(`{p}history`)* — View listening leaderboards, top tracks & recent plays.\n"
            f"**`/wrapped`** — View top artists, tracks & hours listened.\n"
            f"**`/export`** — Export or use `/import` to load playlists (.json/.m3u8/.txt).\n"
            f"**`/config`** — Server settings (color, DJ role, 24/7, SponsorBlock).\n"
            f"**`/refetch`** — Replace a wrong track match with the official release.\n"
            f"**`/stats`** / **`/ping`** — Check performance and latency."
        )
        return title, body

    def rebuild(self):
        self.clear_items()
        b = self.brand
        title, body = self._get_page()

        children: list = [
            ui.TextDisplay(f"### {title}"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(body),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.ActionRow(
                _HelpBtn(
                    self._tab_playback,
                    emoji=ui_ico(b, "play", "▶️"),
                    label="Playback",
                    style=discord.ButtonStyle.primary if self.tab == "playback" else discord.ButtonStyle.secondary,
                ),
                _HelpBtn(
                    self._tab_queue,
                    emoji=ui_ico(b, "queue", "📋"),
                    label="Queue",
                    style=discord.ButtonStyle.primary if self.tab == "queue" else discord.ButtonStyle.secondary,
                ),
                _HelpBtn(
                    self._tab_audio,
                    emoji=ui_ico(b, "dsp", "🎛️"),
                    label="Audio & Lyrics",
                    style=discord.ButtonStyle.primary if self.tab == "audio" else discord.ButtonStyle.secondary,
                ),
                _HelpBtn(
                    self._tab_vault,
                    emoji=ui_ico(b, "like_on", "❤️"),
                    label="Vault & Stats",
                    style=discord.ButtonStyle.primary if self.tab == "vault" else discord.ButtonStyle.secondary,
                ),
            ),
            ui.TextDisplay(f"-# Supports both `/` slash commands and `{b.prefix}` prefix • {b.footer}"),
        ]
        self.add_item(ui.Container(*children, accent_colour=self.accent_color))

    async def _tab_playback(self, interaction: discord.Interaction, _btn):
        self.tab = "playback"
        self.accent_color = color or brand.color
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _tab_queue(self, interaction: discord.Interaction, _btn):
        self.tab = "queue"
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _tab_audio(self, interaction: discord.Interaction, _btn):
        self.tab = "audio"
        self.rebuild()
        await interaction.response.edit_message(view=self)

    async def _tab_vault(self, interaction: discord.Interaction, _btn):
        self.tab = "vault"
        self.rebuild()
        await interaction.response.edit_message(view=self)


class HelpCog(commands.Cog):
    """Interactive studio command guide."""

    def __init__(self, bot):
        self.bot = bot

    @property
    def brand(self):
        return self.bot.brand

    @commands.hybrid_command(name="help", aliases=["h", "commands"])
    async def help_cmd(self, ctx: commands.Context):
        """Explore all music commands, audio filters, and controls."""
        await ctx.defer(ephemeral=True)
        g_col = await get_guild_color(self.brand, ctx.guild.id if ctx.guild else None)
        layout = StudioHelpLayout(self.brand, color=g_col)
        if ctx.interaction is not None:
            await ctx.send(view=layout, ephemeral=True)
        else:
            await ctx.send(view=layout, delete_after=60)


async def setup(bot):
    await bot.add_cog(HelpCog(bot))
