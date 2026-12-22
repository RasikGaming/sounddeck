"""SoundDeck Telemetry & Diagnostics Cog."""
import os
import time
import platform
import discord
from discord import ui
from discord.ext import commands
from utils.audio_source import get_cache_stats
from utils.config import AUDIO_BACKEND, BOT_MODE, BOT_OWNER_IDS, detect_cpu_label, detect_ram_mb, get_guild_color, get_guild_themed_icon
from utils.lavalink_player import get_backend_player as get_player
from utils.permissions import is_bot_owner
from utils.player_ui import StudioCardLayout, b_ico

try:
    import psutil
except ImportError:
    psutil = None


class TelemetryCog(commands.Cog):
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
            p = float(vc.ping)
            return p if p >= 0 else None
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
        g_col = await get_guild_color(b, ctx.guild.id if ctx.guild else None)
        net_ico, clk_ico, vol_ico = b_ico(b, "net", "*"), b_ico(b, "clock", "*"), b_ico(b, "vol", "*")
        ws_ms = self.bot.latency * 1000
        init_card = StudioCardLayout(b, f"{net_ico}  {b.symbol} {b.name} - NETWORK LATENCY", f"{net_ico} **Gateway:** `{ws_ms:.1f} ms`\n{clk_ico} **REST RTT:** `Measuring...`", color=g_col)
        t0 = time.perf_counter()
        msg = await (ctx.send(view=init_card, ephemeral=True) if ctx.interaction is not None else ctx.send(view=init_card, delete_after=12))
        rtt = (time.perf_counter() - t0) * 1000
        ms_val = self._vc_ping_ms(ctx.guild.voice_client if ctx.guild else None)
        v_str = f"`{ms_val:.1f} ms`" if ms_val is not None else "`Idle`"
        final_card = StudioCardLayout(b, f"{net_ico}  {b.symbol} {b.name} - NETWORK LATENCY", f"{net_ico} **Gateway:** `{ws_ms:.1f} ms`\n{clk_ico} **REST RTT:** `{rtt:.1f} ms`\n{vol_ico} **Voice UDP (DAVE):** {v_str}", color=g_col)
        try:
            await msg.edit(view=final_card)
        except discord.HTTPException:
            pass

    @commands.hybrid_command(name="stats")
    async def stats(self, ctx: commands.Context):
        """Check server hardware performance and live bot status."""
        await ctx.defer(ephemeral=True)
        b = self.brand
        if not await is_bot_owner(self.bot, ctx.author):
            card = StudioCardLayout(b, f"{b.symbol} OWNER ONLY", "Only configured **Bot Owner IDs** can view `/stats`.", color=b.error_color)
            return await (ctx.send(view=card, ephemeral=True) if ctx.interaction is not None else ctx.send(view=card, delete_after=5))
        g_col = await get_guild_color(b, ctx.guild.id if ctx.guild else None)
        host_cpu, total_ram_mb, arch = detect_cpu_label(), detect_ram_mb(), platform.machine()
        cpu_ico, ram_ico, clk_ico, dsp_ico, net_ico = (
            b_ico(b, "cpu", "*"), b_ico(b, "ram", "*"), b_ico(b, "clock", "*"), b_ico(b, "dsp", "*"), b_ico(b, "net", "*")
        )
        cpu_pct = f"{psutil.cpu_percent(interval=None):.1f}" if psutil else "0.0"
        mem_mb = (psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)) if psutil else 0.0
        cstats = get_cache_stats()
        local_player = get_player(self.bot, ctx.guild.id) if ctx.guild else None
        eq_ico = (getattr(local_player, "guild_emojis", {}).get("eq_live") if local_player else "") or get_guild_themed_icon(self.bot, ctx.guild.id if ctx.guild else None, "eq_live") or "*"
        active_dsp = local_player.get_dsp_label() if local_player else "Studio Master"
        ws_ms = self.bot.latency * 1000
        ms_val = self._vc_ping_ms(ctx.guild.voice_client if ctx.guild else None)
        voice_str = f"{ms_val:.1f}ms" if ms_val is not None else "Idle"
        cpu_meta = f"`{host_cpu}` | `{cpu_pct}% load`" if arch.lower() in host_cpu.lower() else f"`{host_cpu}` | `{arch}` | `{cpu_pct}% load`"
        hw_block = (
            f"{cpu_ico} **CPU:** {cpu_meta}\n"
            f"{ram_ico} **Memory:** `{mem_mb:.1f} MB` / `{total_ram_mb:,} MB`\n"
            f"{ram_ico} **Top-100 Vault:** `{cstats['tracks']}/{cstats.get('max_tracks', 100)} tracks` | `{cstats['used_mb']:.1f}/{cstats['cap_mb']:.0f} MB` | `{cstats['hit_rate']:.0f}% hits`\n"
            f"{clk_ico} **Uptime:** `{self._format_uptime()}` | {dsp_ico} **Backend:** `{AUDIO_BACKEND}` | `{active_dsp}`"
        )
        fleet = getattr(self.bot, "fleet", [self.bot])
        fleet_lines, active_streams, total_guilds = [], 0, 0
        for bi in fleet:
            bn = bi.brand.name if getattr(bi, "brand", None) else "Bot"
            total_guilds += len(bi.guilds)
            pc = sum(1 for g in bi.guilds if self._vc_active(g.voice_client))
            active_streams += pc
            fleet_lines.append(f"{eq_ico} **{bn}** - `Streaming ({pc} VC)`" if pc else (f"* **{bn}** - `Standby`" if bi.is_ready() else f". **{bn}** - `Connecting...`"))
        show_nodes = (BOT_MODE != "public") or (ctx.author.id in BOT_OWNER_IDS)
        net_block = f"{net_ico} **Gateway:** `{ws_ms:.1f}ms` | **Voice UDP:** `{voice_str}`"
        if show_nodes and fleet_lines:
            net_block += f" | **Streams:** `{active_streams}/{max(total_guilds, len(fleet))}`\n" + "\n".join(fleet_lines)
        children = [ui.TextDisplay(f"### {cpu_ico}  {b.symbol} {b.name} - TELEMETRY"), ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small), ui.TextDisplay(hw_block), ui.Separator(visible=True, spacing=discord.SeparatorSpacing.small), ui.TextDisplay(net_block)]
        if getattr(b, "banner_url", ""):
            children.append(ui.MediaGallery(discord.MediaGalleryItem(media=b.banner_url)))
        children.append(ui.TextDisplay(f"-# {b.footer}"))
        layout = ui.LayoutView(timeout=None)
        layout.add_item(ui.Container(*children, accent_colour=g_col))
        await (ctx.send(view=layout, ephemeral=True) if ctx.interaction is not None else ctx.send(view=layout, delete_after=25))

    @staticmethod
    def _format_uptime() -> str:
        try:
            if psutil:
                el = int(time.time() - psutil.Process(os.getpid()).create_time())
                d, r = divmod(el, 86400); h, r = divmod(r, 3600); m, s = divmod(r, 60)
                return f"{d}d {h}h {m}m {s}s"
        except Exception:
            pass
        return "Online"


async def setup(bot):
    await bot.add_cog(TelemetryCog(bot))
