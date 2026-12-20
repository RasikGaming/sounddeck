"""
Telemetry Cog v4.0 — Components V2 ESF Citadel Fleet Command Center
"""

import os
import time
import platform
import discord
from discord import ui
from discord.ext import commands

from utils.audio_source import get_cache_stats
from utils.config import AUDIO_BACKEND, BOT_MODE, BOT_OWNER_IDS, detect_cpu_label, detect_ram_mb, get_guild_color
from utils.lavalink_player import get_backend_player as get_player
from utils.player_ui import StudioCardLayout, b_ico

try:
    import psutil
except ImportError:
    psutil = None


class TelemetryCog(commands.Cog):
    """Components V2 ESF Citadel diagnostics for latency, silicon, RAM cache & fleet status."""

    def __init__(self, bot):
        self.bot = bot
        if psutil:
            psutil.cpu_percent(interval=None)

    @staticmethod
    def _vc_active(vc) -> bool:
        if vc is None:
            return False
        if hasattr(vc, "playing"):
            return bool(vc.playing or getattr(vc, "paused", False))
        return bool(vc.is_playing() or vc.is_paused())

    @staticmethod
    def _vc_ping_ms(vc) -> float | None:
        if vc is None:
            return None
        if hasattr(vc, "ping") and getattr(vc, "ping", -1) is not None:
            ping = float(vc.ping)
            return ping if ping >= 0 else None
        lat = getattr(vc, "latency", None)
        return (float(lat) * 1000.0) if lat is not None else None

    @property
    def brand(self):
        return self.bot.brand

    @commands.hybrid_command(name="ping")
    async def ping(self, ctx: commands.Context):
        """Check bot response speed and voice connection latency."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        net_ico = b_ico(b, "net", "🌐")
        clk_ico = b_ico(b, "clock", "⏱️")
        vol_ico = b_ico(b, "vol", "🔊")

        ws_latency = self.bot.latency * 1000
        g_col = await get_guild_color(b, ctx.guild.id if ctx.guild else None)
        init_card = StudioCardLayout(
            b,
            color=g_col,
            f"{net_ico}  {b.symbol} {b.name} • NETWORK LATENCY",
            f"{net_ico} **Gateway:** `{ws_latency:.1f} ms`\n{clk_ico} **REST RTT:** `Measuring...`",
        )

        rest_start = time.perf_counter()
        msg = (
            await ctx.send(view=init_card, ephemeral=True)
            if ctx.interaction is not None
            else await ctx.send(view=init_card, delete_after=12)
        )
        rest_rtt = (time.perf_counter() - rest_start) * 1000

        vc = ctx.guild.voice_client if ctx.guild else None
        ms_val = self._vc_ping_ms(vc)
        voice_val = f"`{ms_val:.1f} ms`" if ms_val is not None else "`Idle`"

        final_card = StudioCardLayout(
            b,
            color=g_col,
            f"{net_ico}  {b.symbol} {b.name} • NETWORK LATENCY",
            (
                f"{net_ico} **Gateway:** `{ws_latency:.1f} ms`\n"
                f"{clk_ico} **REST RTT:** `{rest_rtt:.1f} ms`\n"
                f"{vol_ico} **Voice UDP (DAVE):** {voice_val}"
            ),
        )
        try:
            await msg.edit(view=final_card)
        except discord.HTTPException:
            pass

    @commands.hybrid_command(name="stats")
    async def stats(self, ctx: commands.Context):
        """Check server hardware performance and live bot status."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        host_cpu = detect_cpu_label()
        total_ram_mb = detect_ram_mb()
        arch = platform.machine()

        cpu_ico = b_ico(b, "cpu", "🖥️")
        ram_ico = b_ico(b, "ram", "⚡")
        clk_ico = b_ico(b, "clock", "⏱️")
        dsp_ico = b_ico(b, "dsp", "🎛️")
        net_ico = b_ico(b, "net", "🌐")
        eq_ico = b_ico(b, "eq_live", "◉")

        if psutil:
            cpu_pct = f"{psutil.cpu_percent(interval=None):.1f}"
            process = psutil.Process(os.getpid())
            mem_mb = process.memory_info().rss / (1024 * 1024)
        else:
            cpu_pct = "0.0"
            mem_mb = 0.0

        cstats = get_cache_stats()
        local_player = get_player(self.bot, ctx.guild.id) if ctx.guild else None
        active_dsp = local_player.get_dsp_label() if local_player else "Studio Master"

        ws_latency = self.bot.latency * 1000
        local_vc = ctx.guild.voice_client if ctx.guild else None
        ms_val = self._vc_ping_ms(local_vc)
        voice_str = f"{ms_val:.1f}ms" if ms_val is not None else "Idle"

        fleet = getattr(self.bot, "fleet", [self.bot])
        fleet_lines = []
        active_streams = 0
        total_guilds = 0
        for bot_inst in fleet:
            bn = bot_inst.brand.name if getattr(bot_inst, "brand", None) else "Bot"
            total_guilds += len(bot_inst.guilds)
            playing_count = 0
            for g in bot_inst.guilds:
                vc = g.voice_client
                if self._vc_active(vc):
                    playing_count += 1
                    active_streams += 1
            if playing_count > 0:
                fleet_lines.append(f"{eq_ico} **{bn}** — `Streaming ({playing_count} VC)`")
            elif bot_inst.is_ready():
                fleet_lines.append(f"◉ **{bn}** — `Standby`")
            else:
                fleet_lines.append(f"◌ **{bn}** — `Connecting...`")

        hw_block = (
            f"{cpu_ico} **Silicon:** `{host_cpu}` • `{cpu_pct}% load`\n"
            f"{ram_ico} **Memory:** `{mem_mb:.1f} MB` / `{total_ram_mb:,} MB`\n"
            f"{ram_ico} **Top-100 Vault:** `{cstats['tracks']}/{cstats.get('max_tracks', 100)} tracks` • `{cstats['used_mb']:.1f}/{cstats['cap_mb']:.0f} MB` • `{cstats['hit_rate']:.0f}% hits`\n"
            f"{clk_ico} **Uptime:** `{self._format_uptime()}`  •  {dsp_ico} **Backend:** `{AUDIO_BACKEND}`  •  `{active_dsp}`"
        )

        show_nodes = (BOT_MODE != 'public') or (ctx.author.id in BOT_OWNER_IDS)
        if show_nodes and fleet_lines:
            fleet_block = (
                f"{net_ico} **Gateway:** `{ws_latency:.1f}ms`  •  **Voice UDP:** `{voice_str}`  •  "
                f"**Streams:** `{active_streams}/{max(total_guilds, len(fleet))}`\n"
                + "\n".join(fleet_lines)
            )
        else:
            fleet_block = f"{net_ico} **Gateway:** `{ws_latency:.1f}ms`  •  **Voice UDP:** `{voice_str}`"

        children: list = [
            ui.TextDisplay(f"### {cpu_ico}  {b.symbol} {b.name} • TELEMETRY"),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(hw_block),
            ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small),
            ui.TextDisplay(fleet_block),
        ]
        if getattr(b, "banner_url", ""):
            children.append(ui.MediaGallery(discord.MediaGalleryItem(media=b.banner_url)))
        children.append(ui.TextDisplay(f"-# {b.footer}"))

        layout = ui.LayoutView(timeout=None)
        layout.add_item(ui.Container(*children, accent_colour=await get_guild_color(b, ctx.guild.id if ctx.guild else None)))
        if ctx.interaction is not None:
            await ctx.send(view=layout, ephemeral=True)
        else:
            await ctx.send(view=layout, delete_after=25)

    @staticmethod
    def _cookie_health() -> str:
        cpath = os.path.join(os.getcwd(), "cookies.txt")
        if not os.path.isfile(cpath):
            return "`Missing`"
        try:
            exp = []
            with open(cpath, "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith("#") or not line.strip():
                        continue
                    parts = line.strip().split("\t")
                    if len(parts) >= 7 and parts[4].isdigit() and int(parts[4]) > 0:
                        exp.append(int(parts[4]))
            if not exp:
                return "`No expiry info`"
            days = (min(exp) - int(time.time())) // 86400
            return f"`{days}d left`" if days >= 30 else f"`⚠️ {days}d left (refresh soon)`"
        except Exception:
            return "`Unreadable`"

    @staticmethod
    def _format_uptime() -> str:
        try:
            if psutil:
                p = psutil.Process(os.getpid())
                elapsed = int(time.time() - p.create_time())
                days, rem = divmod(elapsed, 86400)
                hours, rem = divmod(rem, 3600)
                mins, secs = divmod(rem, 60)
                return f"{days}d {hours}h {mins}m {secs}s"
        except Exception:
            pass
        return "Online"


async def setup(bot):
    await bot.add_cog(TelemetryCog(bot))
